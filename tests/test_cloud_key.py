"""Stations that use a key issued by Jackery's cloud."""

import base64
import json
import struct
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from bleak import BleakClient
from homeassistant.core import HomeAssistant
from homeassistant.helpers import frame
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.private_jack import coordinator as module
from custom_components.private_jack import sensor, switch
from custom_components.private_jack.config_flow import PrivateJackConfigFlow
from custom_components.private_jack.const import DOMAIN
from custom_components.private_jack.lib import ble_client
from custom_components.private_jack.lib.commands import ActionId, CloudKeyCommandBuilder
from custom_components.private_jack.lib.crypto import CloudKeyEncryption

KEY = base64.b64encode(b"0123456789abcdef").decode()
OTHER_KEY = base64.b64encode(b"fedcba9876543210").decode()
STATUS = {"rb": 80, "ip": 5, "acip": 0, "op": 10, "acov": 2297, "oac": 0, "oacl1": 0, "oacl2": 0, "odc": 1}


class Station:
    """Answers like a model 27 station, splitting its status into pages."""

    def __init__(self, key=KEY):
        self.cipher = CloudKeyEncryption(key)
        self.state = dict(STATUS)
        self.received = []
        self.notify = None
        self.drop_page = None
        self.transport = Mock(spec=BleakClient, is_connected=True)
        self.transport.start_notify = AsyncMock(side_effect=self._start_notify)
        self.transport.write_gatt_char = AsyncMock(side_effect=self._write)

    async def _start_notify(self, _char, handler):
        self.notify = handler

    def send(self, action, msg_type, body, page_size=40):
        data = json.dumps(body).encode()
        pages = [data[i:i + page_size] for i in range(0, len(data), page_size)]
        for number, page in enumerate(pages, 1):
            if number == self.drop_page:
                continue
            header = struct.pack(">7H", 1, number, len(pages), action, msg_type, 1, len(page))
            message = "DFED" + (header + page).hex()
            self.notify(None, bytes.fromhex(self.cipher.encrypt(message)))

    async def _write(self, _char, data, response=False):
        plain = self.cipher.decrypt(data)
        # Newer stations push changes whether or not they understood the message.
        self.send(0, 4, {"ot": 900})
        if plain is None:
            return
        message = bytes.fromhex(plain)
        _, _, _, action, msg_type, _, length = struct.unpack(">7H", message[2:16])
        body = json.loads(message[16:])
        assert len(message) == 16 + length
        self.received.append((action, msg_type, body))
        if msg_type == 3:
            self.send(6, 3, self.state)
        elif msg_type == 4:
            self.state.update(body)
            self.send(action, 4, body)


@pytest.fixture
def setup(monkeypatch, tmp_path):
    async def no_wait(_seconds):
        return None

    async def build(station, key=KEY):
        hass = HomeAssistant(str(tmp_path))
        frame.async_setup(hass)
        monkeypatch.setattr(ble_client.asyncio, "sleep", no_wait)
        monkeypatch.setattr(module, "async_ble_device_from_address", Mock())
        monkeypatch.setattr(module, "establish_connection", AsyncMock(return_value=station.transport))
        data = {"device_address": "test", "model_code": 27, "bluetooth_key": key}
        coordinator = module.JackeryBleCoordinator(hass, data)
        entry = SimpleNamespace(entry_id="test", data=data, async_on_unload=Mock())
        hass.data[DOMAIN] = {"test": coordinator}
        return coordinator, entry

    return build


def test_message_layout():
    command = CloudKeyCommandBuilder().set_ac_line_output(1, True)
    assert command == "DFED" + "0001" * 3 + "000D" + "0004" + "0001" + "000B" + b'{"oacl1":1}'.hex().upper()
    first, second = (CloudKeyEncryption(KEY).encrypt(command) for _ in range(2))
    assert first[:32] != second[:32]
    assert CloudKeyEncryption(KEY).decrypt(bytes.fromhex(first)) == command
    assert CloudKeyEncryption(OTHER_KEY).decrypt(bytes.fromhex(first)) is None
    assert CloudKeyEncryption(KEY).decrypt(b"") is None
    assert CloudKeyEncryption(KEY).decrypt(bytes(17)) is None


def test_unmapped_action_is_refused():
    with pytest.raises(ValueError):
        CloudKeyCommandBuilder().build_command(ActionId.DELETE_STRATEGY, 4)


@pytest.mark.asyncio
async def test_status_and_entities(setup):
    station = Station()
    coordinator, entry = await setup(station)
    coordinator.data = await coordinator._async_update_data()
    assert coordinator.data == {**STATUS, "ot": 900}

    switches, sensors = [], []
    await switch.async_setup_entry(coordinator.hass, entry, switches.extend)
    await sensor.async_setup_entry(coordinator.hass, entry, sensors.extend)
    assert {s.entity_description.key for s in switches} == {"ac_output_1", "ac_output_2", "dc_output"}
    values = {s.entity_description.key: s.native_value for s in sensors if type(s) is sensor.JackeryBleSensor}
    assert values == {"rb": 80, "ip": 5, "op": 10, "acip": 0, "_solar_input": 5, "acov": 229.7}

    by_key = {s.entity_description.key: s for s in switches}
    coordinator.async_request_refresh = AsyncMock()
    await by_key["ac_output_2"].async_turn_on()
    assert station.received[-1] == (13, 4, {"oacl2": 1})
    await by_key["dc_output"].async_turn_off()
    assert station.received[-1] == (10, 4, {"odc": 0})
    coordinator.data = await coordinator._async_update_data()
    assert by_key["ac_output_2"].is_on and not by_key["ac_output_1"].is_on and not by_key["dc_output"].is_on


@pytest.mark.asyncio
async def test_lost_page_is_not_a_status(setup):
    station = Station()
    station.drop_page = 2
    coordinator, _ = await setup(station)
    with pytest.raises(UpdateFailed, match="No complete status"):
        await coordinator._async_update_data()
    station.drop_page = None
    assert (await coordinator._async_update_data())["rb"] == 80


@pytest.mark.asyncio
async def test_wrong_key_is_reported(setup):
    coordinator, _ = await setup(Station(), key=OTHER_KEY)
    with pytest.raises(UpdateFailed, match="Check the Bluetooth key"):
        await coordinator._async_update_data()


def make_flow(model_code):
    flow = PrivateJackConfigFlow()
    flow.async_set_unique_id = AsyncMock()
    flow._abort_if_unique_id_configured = Mock()
    flow._discovered_devices = {"test": {
        "device_name": "HT", "device_type": "portable", "model_code": model_code, "encryption_key": "x",
    }}
    flow.async_create_entry = lambda title, data: {"type": "create_entry", "data": data}
    flow.async_show_form = lambda **kwargs: {"type": "form", **kwargs}
    return flow


@pytest.mark.asyncio
@pytest.mark.parametrize(("model_code", "asks"), [(8, False), (21, True), (27, True), (99, True), (None, True)])
async def test_flow_asks_for_key_only_when_it_may_be_needed(model_code, asks):
    result = await make_flow(model_code).async_step_user({"device": "test"})
    assert result["type"] == ("form" if asks else "create_entry")


@pytest.mark.asyncio
async def test_flow_checks_the_key():
    flow = make_flow(27)
    await flow.async_step_user({"device": "test"})
    assert (await flow.async_step_bluetooth_key({}))["errors"] == {"bluetooth_key": "key_required"}
    for bad in ("not a key", "MDEy", "é"):
        assert (await flow.async_step_bluetooth_key({"bluetooth_key": bad}))["errors"] == {"bluetooth_key": "invalid_key"}
    result = await flow.async_step_bluetooth_key({"bluetooth_key": f" {KEY} "})
    assert result["data"]["bluetooth_key"] == KEY

    flow = make_flow(21)
    await flow.async_step_user({"device": "test"})
    assert (await flow.async_step_bluetooth_key({}))["data"]["bluetooth_key"] is None


@pytest.mark.asyncio
async def test_reconfigure_sets_the_key():
    flow = make_flow(27)
    entry = SimpleNamespace(data={"model_code": 27})
    flow._get_reconfigure_entry = lambda: entry
    flow.async_update_reload_and_abort = Mock()
    await flow.async_step_reconfigure({"bluetooth_key": KEY})
    flow.async_update_reload_and_abort.assert_called_once_with(entry, data_updates={"bluetooth_key": KEY})
