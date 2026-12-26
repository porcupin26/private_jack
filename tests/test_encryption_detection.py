"""Unknown model codes must settle on the cipher the device really uses."""

import base64
from unittest.mock import AsyncMock, Mock

import pytest
from bleak import BleakClient

from custom_components.private_jack import coordinator as coordinator_module
from custom_components.private_jack.lib import ble_client
from custom_components.private_jack.lib.ble_client import JackeryBleClient
from custom_components.private_jack.lib.commands import CommandBuilder
from custom_components.private_jack.lib.crypto import (
    AutoDetectEncryption,
    PortableAESEncryption,
    PortableRC4Encryption,
)

KEY = "00112233445566778899aabbccddeeff0011223344"
# Payload layout: 2 header bytes, 2 length bytes, then JSON.
REPLY = "DFEC" + "00010009" + b'{"rb":80}'.hex()


async def connect(model_code, cipher, *, unsolicited=False):
    """Connect to a fake station that only understands one cipher."""
    station = cipher(KEY)
    transport = Mock(spec=BleakClient, is_connected=True)
    transport.start_notify = AsyncMock()
    jackery = JackeryBleClient(KEY, model_code=model_code)
    understood = []

    async def write(_char, data, response=False):
        plain = station.decrypt(data)
        if plain:
            understood.append(plain)
        if plain or unsolicited:
            jackery._handle_notification(None, bytes.fromhex(station.encrypt(REPLY)))

    transport.write_gatt_char = AsyncMock(side_effect=write)
    await jackery.connect_with_client(transport, raise_on_error=True)
    return jackery, understood


@pytest.fixture(autouse=True)
def short_waits(monkeypatch):
    """Shorten the per-cipher reply timeout."""
    real = ble_client.asyncio.wait_for
    monkeypatch.setattr(ble_client.asyncio, "wait_for", lambda aw, timeout: real(aw, 0.05))


@pytest.mark.parametrize(
    ("model_code", "expected"),
    [(8, PortableRC4Encryption), (21, PortableAESEncryption),
     (27, AutoDetectEncryption), (None, AutoDetectEncryption)],
)
def test_cipher_for_model_code(model_code, expected):
    jackery = JackeryBleClient(KEY, model_code=model_code)
    jackery._setup_encryption()
    assert type(jackery.encryption) is expected


@pytest.mark.asyncio
@pytest.mark.parametrize("unsolicited", [False, True])
@pytest.mark.parametrize("cipher", [PortableRC4Encryption, PortableAESEncryption])
async def test_control_after_detection_uses_the_right_cipher(cipher, unsolicited):
    jackery, understood = await connect(27, cipher, unsolicited=unsolicited)
    assert jackery.needs_encryption_detection

    assert await jackery.send_command(CommandBuilder().query_device_property())
    assert not jackery.needs_encryption_detection

    # A corrupt packet must not undo the detection.
    jackery._handle_notification(None, bytes(48))
    understood.clear()
    await jackery.send_command(CommandBuilder().query_device_property(), wait_response=False)
    assert len(understood) == 1


@pytest.mark.asyncio
async def test_first_control_after_connect_reaches_an_aes_station(monkeypatch):
    """A control write must not be the first, undetected message on a new connection."""
    def init(self, hass, *args, **kwargs):
        self.hass = hass

    monkeypatch.setattr(coordinator_module.DataUpdateCoordinator, "__init__", init)
    coordinator = coordinator_module.JackeryBleCoordinator(
        Mock(), {coordinator_module.CONF_DEVICE_ADDRESS: "test"}
    )
    coordinator._encryption_key = base64.b64encode(bytes.fromhex(KEY)).decode()
    coordinator._model_code = 27
    station = PortableAESEncryption(KEY)
    transport = Mock(spec=BleakClient, is_connected=True)
    undecodable, understood = [], []

    async def write(_char, data, response=False):
        plain = station.decrypt(data)
        (understood if plain else undecodable).append(plain)
        if plain:
            coordinator_notify(None, bytes.fromhex(station.encrypt(REPLY)))

    async def start_notify(_char, handler):
        nonlocal coordinator_notify
        coordinator_notify = handler

    coordinator_notify = None
    transport.write_gatt_char = AsyncMock(side_effect=write)
    transport.start_notify = AsyncMock(side_effect=start_notify)
    monkeypatch.setattr(coordinator_module, "async_ble_device_from_address", Mock())
    monkeypatch.setattr(coordinator_module, "establish_connection", AsyncMock(return_value=transport))
    monkeypatch.setattr(coordinator, "async_request_refresh", AsyncMock())

    assert await coordinator.send_control_command(CommandBuilder().query_device_property())
    assert len(undecodable) == 1  # Only the RC4 probe.
    assert len(understood) == 3  # AES probe, time sync, then the control.
