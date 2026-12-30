"""Model 20 and 21 stations with a Jackery key, and stations not identified by their first broadcast."""

import base64
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from bleak import BleakClient
from homeassistant.core import HomeAssistant
from homeassistant.helpers import frame
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.private_jack import coordinator as module
from custom_components.private_jack.config_flow import PrivateJackConfigFlow
from custom_components.private_jack.lib import ble_client
from custom_components.private_jack.lib.commands import CommandBuilder
from custom_components.private_jack.lib.crypto import PortableAESEncryption

KEY = base64.b64encode(b"0123456789abcdef").decode()
DERIVED_KEY = base64.b64encode(b"fedcba9876543210").decode()
STATUS = {"rb": 80, "ip": 5, "acip": 0, "op": 10, "oac": 0, "odc": 1}


class Station:
    """Answers in three pages, using the key itself as a fixed IV."""

    def __init__(self):
        self.cipher = PortableAESEncryption(KEY, key_is_base64=True)
        self.received = []
        self.transport = Mock(spec=BleakClient, is_connected=True)
        self.transport.start_notify = AsyncMock(side_effect=self._start_notify)
        self.transport.write_gatt_char = AsyncMock(side_effect=self._write)

    async def _start_notify(self, _char, handler):
        self.notify = handler

    async def _write(self, _char, data, response=False):
        plain = self.cipher.decrypt(data)
        self.received.append(plain)
        if plain is None:
            self.notify(None, bytes(16))  # A reply the client can't read.
        elif plain == CommandBuilder().query_device_property()[4:].upper():
            body = json.dumps(STATUS).encode()
            size = -(-len(body) // 3)
            for page in range(3):
                part = body[page * size:(page + 1) * size]
                message = f"DFEC80FC{len(part):04X}{page + 1:04X}0003" + part.hex()
                self.notify(None, bytes.fromhex(self.cipher.encrypt(message)))


@pytest.fixture
def build(monkeypatch, tmp_path):
    async def no_wait(_seconds):
        return None

    async def _build(station, model_code, key):
        hass = HomeAssistant(str(tmp_path))
        frame.async_setup(hass)
        monkeypatch.setattr(ble_client.asyncio, "sleep", no_wait)
        monkeypatch.setattr(module, "async_ble_device_from_address", Mock())
        monkeypatch.setattr(module, "establish_connection", AsyncMock(return_value=station.transport))
        return module.JackeryBleCoordinator(hass, {
            "device_address": "test", "model_code": model_code,
            "encryption_key": DERIVED_KEY, "bluetooth_key": key,
        })

    return _build


@pytest.mark.asyncio
@pytest.mark.parametrize("model_code", [20, 21])
async def test_jackery_key_with_the_older_format(build, model_code):
    station = Station()
    coordinator = await build(station, model_code, KEY)
    assert await coordinator._async_update_data() == STATUS
    assert None not in station.received
    assert type(coordinator.command_builder) is CommandBuilder
    assert not coordinator.uses_cloud_protocol


@pytest.mark.asyncio
async def test_missing_key_is_suggested(build):
    coordinator = await build(Station(), 20, None)
    with pytest.raises(UpdateFailed, match="may need a Bluetooth key"):
        await coordinator._async_update_data()


@pytest.mark.asyncio
async def test_scan_waits_for_a_broadcast_that_identifies_the_station(monkeypatch):
    client = ble_client.JackeryBleClient()
    full = {"mfr": 1}
    monkeypatch.setattr(
        client, "_extract_key_from_advertisement",
        lambda mfr, _svc: ("key", "serial", 20) if mfr == full else (None, None, None),
    )

    class Scanner:
        def __init__(self, detection_callback):
            self.callback = detection_callback

        async def start(self):
            device = SimpleNamespace(name="HT", address="test")
            for mfr in ({}, full, {"mfr": 2}, {}):
                self.callback(device, SimpleNamespace(manufacturer_data=mfr, service_data={"s": 1}, rssi=-50))
            self.callback(SimpleNamespace(name="HT", address="other"),
                          SimpleNamespace(manufacturer_data={}, service_data={}, rssi=-50))

        async def stop(self):
            pass

    monkeypatch.setattr(ble_client, "BleakScanner", Scanner)
    found = {d.address: d for d in await client.scan(timeout=0)}
    assert (found["test"].device_sn, found["test"].model_code) == ("serial", 20)
    assert found["other"].model_code is None


@pytest.mark.asyncio
async def test_unidentified_station_warns_but_can_continue(caplog):
    flow = PrivateJackConfigFlow()
    flow.async_set_unique_id = AsyncMock()
    flow._abort_if_unique_id_configured = Mock()
    flow._discovered_devices = {"test": {"device_name": "HT", "device_type": "portable"}}
    flow.async_create_entry = lambda title, data: {"type": "create_entry", "data": data}
    flow.async_show_form = lambda **kwargs: {"type": "form", **kwargs}

    result = await flow.async_step_user({"device": "test"})
    assert (result["step_id"], result["errors"]) == ("bluetooth_key", {"base": "not_identified"})
    assert "did not broadcast its serial number" in caplog.text
    assert (await flow.async_step_bluetooth_key({}))["type"] == "create_entry"
