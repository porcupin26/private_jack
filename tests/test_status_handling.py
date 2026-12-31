"""Dropouts, switch states after commands, energy totals, entity setup and diagnostics."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import pytest_asyncio
from bleak.exc import BleakError
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import frame
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.private_jack import coordinator as module
from custom_components.private_jack import select, sensor, switch
from custom_components.private_jack.const import DOMAIN, MAX_FAILED_POLLS
from custom_components.private_jack.diagnostics import async_get_config_entry_diagnostics
from custom_components.private_jack.lib.ble_client import JackeryBleClient

pytestmark = pytest.mark.asyncio

STATUS = {"rb": 80, "ip": 300, "acip": 100, "op": 60, "oac": 0, "odc": 1, "sfc": 0, "cs": 0}
PRIVATE = {
    "device_address": "00:00:00:00:00:01", "device_name": "Jackery_SERIAL1", "device_sn": "SERIAL1",
    "encryption_key": "derivedsecret", "bluetooth_key": "cloudsecret",
}


@pytest.fixture
def clock(monkeypatch):
    now = SimpleNamespace(value=1000.0)
    monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: now.value))

    async def sleep(seconds):
        now.value += seconds

    monkeypatch.setattr(module, "asyncio", SimpleNamespace(sleep=sleep, Lock=module.asyncio.Lock))
    return now


@pytest_asyncio.fixture
async def station(tmp_path, clock):
    hass = HomeAssistant(str(tmp_path))
    frame.async_setup(hass)
    entry = SimpleNamespace(
        entry_id="test", data={**PRIVATE, "model_code": 20, "device_type": "portable"},
        async_on_unload=Mock(), state=ConfigEntryState.LOADED, reason=None,
    )
    coordinator = module.JackeryBleCoordinator(hass, entry.data)
    client = Mock(
        spec=JackeryBleClient, is_connected=True, decryption_failed=False, encryption=None,
    )
    client.get_detected_encryption_type.return_value = "aes_portable"
    client.send_command_collect_all.return_value = [dict(STATUS)]
    coordinator._client = client
    hass.data[DOMAIN] = {"test": coordinator}
    yield SimpleNamespace(hass=hass, entry=entry, coordinator=coordinator, client=client)
    await coordinator.async_shutdown()


async def set_up(station, *platforms):
    entities = {}
    def add(new):
        for entity in new:
            entity.async_write_ha_state = Mock()
            key = getattr(getattr(entity, "entity_description", None), "key", "signal")
            assert key not in entities
            entities[key] = entity
    for platform in platforms:
        await platform.async_setup_entry(station.hass, station.entry, add)
    return entities


@pytest.mark.parametrize("failure", [[], BleakError("gone"), RuntimeError("gone")])
async def test_short_dropouts_keep_the_last_values(station, failure):
    poll = station.coordinator.async_refresh
    collect = station.client.send_command_collect_all
    await poll()
    reading = station.coordinator.last_reading
    if isinstance(failure, Exception):
        collect.side_effect = failure
    else:
        collect.return_value = failure
    for _ in range(MAX_FAILED_POLLS - 1):
        await poll()
        assert station.coordinator.last_update_success
        assert station.coordinator.data == STATUS
        assert station.coordinator.last_reading == reading
    await poll()
    assert not station.coordinator.last_update_success

    collect.side_effect, collect.return_value = None, [dict(STATUS)]
    await poll()
    assert station.coordinator.last_update_success and station.coordinator.failed_polls == 0


async def test_first_poll_is_not_tolerated(station):
    station.client.send_command_collect_all.return_value = []
    with pytest.raises(UpdateFailed):
        await station.coordinator._async_update_data()


async def test_only_reported_entities_are_added(station):
    await station.coordinator.async_refresh()
    entities = await set_up(station, sensor, switch, select)
    assert set(entities) == {
        "signal", "rb", "ip", "op", "acip", "_solar_input", "input_energy", "output_energy",
        "solar_energy", "ac_output", "dc_output", "super_charge", "charge_mode",
    }
    station.client.send_command_collect_all.return_value = [{**STATUS, "lm": 0, "ups": 1, "ast": 0}]
    await station.coordinator.async_refresh()
    await station.coordinator.async_refresh()
    assert {"light_mode", "ups_mode", "auto_power_off"} <= set(entities)
    assert "usb_output" not in entities


async def test_command_shows_until_a_newer_status(station):
    await station.coordinator.async_refresh()
    entities = await set_up(station, switch)
    station.coordinator.async_request_refresh = AsyncMock()  # Delayed, as after a quick second command.
    await entities["super_charge"].async_turn_on()
    assert entities["super_charge"].is_on
    station.client.send_command_collect_all.return_value = [dict(STATUS)]
    await station.coordinator.async_refresh()
    assert not entities["super_charge"].is_on  # The station didn't accept it.


async def test_status_read_before_a_command_does_not_undo_it(station):
    await station.coordinator.async_refresh()
    entities = await set_up(station, switch)
    station.coordinator.async_request_refresh = AsyncMock()

    async def poll(*_args, **_kwargs):
        await entities["super_charge"].async_turn_on()
        return [dict(STATUS)]

    station.client.send_command_collect_all.side_effect = poll
    await station.coordinator.async_refresh()
    assert entities["super_charge"].is_on
    assert not entities["ac_output"].is_on


async def test_energy_totals(station, clock):
    await station.coordinator.async_refresh()
    entities = await set_up(station, sensor)
    energy = {key: entities[key] for key in ("input_energy", "output_energy", "solar_energy")}
    for entity in energy.values():
        entity.async_get_last_sensor_data = AsyncMock(return_value=SimpleNamespace(native_value=1.5))
        entity.async_get_last_state = AsyncMock(return_value=None)
        entity.hass = station.hass
        await entity.async_added_to_hass()

    def totals():
        return [round(entity.native_value, 6) for entity in energy.values()]

    assert totals() == [1.5, 1.5, 1.5]
    clock.value += 60
    await station.coordinator.async_refresh()
    assert totals() == [1.505, 1.501, round(1.5 + 200 / 60_000, 6)]

    before = totals()
    station.client.send_command_collect_all.return_value = []
    clock.value += 30
    await station.coordinator.async_refresh()
    assert totals() == before  # Kept values are not counted again.
    clock.value += 30
    station.client.send_command_collect_all.return_value = [{**STATUS, "ip": 100}]
    await station.coordinator.async_refresh()
    assert totals()[0] == pytest.approx(before[0] + 200 / 60_000, abs=2e-6)

    before = totals()
    clock.value += 3600
    await station.coordinator.async_refresh()
    assert totals() == before  # A long gap is left out.


async def test_diagnostics_hide_private_data(station):
    station.client.send_command_collect_all.return_value = [{
        **STATUS, "wname": "HomeWifi", "wip": "192.168.1.5", "mac": "AABBCC", "grdAccSn": 12345,
        "nested": [{"sn": "SERIAL1", "ec": 0}],
    }]
    await station.coordinator.async_refresh()
    station.coordinator.last_error = "Jackery_SERIAL1 (00:00:00:00:00:01) not found"
    result = await async_get_config_entry_diagnostics(station.hass, station.entry)
    text = json.dumps(result)
    for private in (*PRIVATE.values(), "HomeWifi", "192.168.1.5", "AABBCC", "12345"):
        assert private not in text
    assert result["entry"]["model_code"] == 20
    assert result["status"]["rb"] == 80 and result["status"]["nested"][0]["ec"] == 0
    assert "not found" in result["last_error"]


async def test_diagnostics_when_setup_failed(station):
    station.hass.data[DOMAIN] = {}
    station.entry.state, station.entry.reason = ConfigEntryState.SETUP_RETRY, "SERIAL1 did not answer"
    result = await async_get_config_entry_diagnostics(station.hass, station.entry)
    assert result["state"] == "setup_retry"
    assert "did not answer" in result["setup_error"] and "SERIAL1" not in json.dumps(result)
