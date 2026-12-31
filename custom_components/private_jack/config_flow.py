"""Config flow for Private Jack integration."""

import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig, TextSelectorType

from .const import (
    DOMAIN,
    CONF_BLUETOOTH_KEY,
    CONF_DEVICE_ADDRESS,
    CONF_DEVICE_NAME,
    CONF_DEVICE_SN,
    CONF_DEVICE_TYPE,
    CONF_ENCRYPTION_KEY,
    CONF_MODEL_CODE,
    DEFAULT_SCAN_TIMEOUT,
)
from .lib.ble_client import scan_devices
from .lib.crypto import CLOUD_KEY_MODEL_CODES, RC4_MODEL_CODES, decode_bluetooth_key

_LOGGER = logging.getLogger(__name__)


class PrivateJackConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Private Jack."""

    VERSION = 1

    def __init__(self) -> None:
        self._discovered_devices: dict[str, dict[str, Any]] = {}
        self._pending_data: dict[str, Any] = {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the initial step - scan for devices."""
        errors: dict[str, str] = {}

        if user_input is not None:
            address = user_input["device"]
            device_info = self._discovered_devices[address]

            await self.async_set_unique_id(address)
            self._abort_if_unique_id_configured()

            self._pending_data = {
                CONF_DEVICE_ADDRESS: address,
                CONF_DEVICE_NAME: device_info[CONF_DEVICE_NAME],
                CONF_DEVICE_SN: device_info.get(CONF_DEVICE_SN, ""),
                CONF_DEVICE_TYPE: device_info[CONF_DEVICE_TYPE],
                CONF_ENCRYPTION_KEY: device_info.get(CONF_ENCRYPTION_KEY),
                CONF_MODEL_CODE: device_info.get(CONF_MODEL_CODE),
            }
            if (
                device_info[CONF_DEVICE_TYPE] == "box"
                or device_info.get(CONF_MODEL_CODE) in RC4_MODEL_CODES
            ):
                return self._create_entry()
            if device_info.get(CONF_MODEL_CODE) is None:
                _LOGGER.warning(
                    "%s did not broadcast its serial number and model, so its key and message "
                    "format are unknown. If it does not work, restart the whole Home Assistant "
                    "system (not just Home Assistant), then remove the station and add it again",
                    address,
                )
                return self._show_key_form("bluetooth_key", {"base": "not_identified"})
            return await self.async_step_bluetooth_key()

        # Scan for devices
        try:
            devices = await scan_devices(timeout=DEFAULT_SCAN_TIMEOUT)
        except Exception as e:
            _LOGGER.error("BLE scan failed: %s", e)
            errors["base"] = "scan_failed"
            devices = []

        if not devices and not errors:
            errors["base"] = "no_devices_found"

        self._discovered_devices = {}
        device_options = {}

        for device in devices:
            self._discovered_devices[device.address] = {
                CONF_DEVICE_NAME: device.name,
                CONF_DEVICE_SN: device.device_sn,
                CONF_DEVICE_TYPE: device.device_type,
                CONF_ENCRYPTION_KEY: device.encryption_key,
                CONF_MODEL_CODE: device.model_code,
            }
            label = f"{device.name} ({device.address})"
            if device.device_sn:
                label += f" - SN:{device.device_sn}"
            device_options[device.address] = label

        if not device_options:
            return self.async_show_form(
                step_id="user",
                data_schema=vol.Schema({}),
                errors=errors,
            )

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {vol.Required("device"): vol.In(device_options)}
            ),
            errors=errors,
        )

    def _create_entry(self) -> ConfigFlowResult:
        return self.async_create_entry(
            title=self._pending_data[CONF_DEVICE_NAME], data=self._pending_data
        )

    async def async_step_bluetooth_key(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the key that newer stations need."""
        key, errors = self._check_key(user_input, self._pending_data.get(CONF_MODEL_CODE))
        if user_input is not None and not errors:
            self._pending_data[CONF_BLUETOOTH_KEY] = key
            return self._create_entry()
        return self._show_key_form("bluetooth_key", errors)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Set, replace or clear the key of an existing station."""
        entry = self._get_reconfigure_entry()
        key, errors = self._check_key(user_input, entry.data.get(CONF_MODEL_CODE))
        if user_input is not None and not errors:
            return self.async_update_reload_and_abort(
                entry, data_updates={CONF_BLUETOOTH_KEY: key}
            )
        return self._show_key_form("reconfigure", errors)

    @staticmethod
    def _check_key(
        user_input: dict[str, Any] | None, model_code: int | None
    ) -> tuple[str | None, dict[str, str]]:
        """Return the entered key, or None if it was left empty, and any form errors."""
        if user_input is None:
            return None, {}
        key = user_input.get(CONF_BLUETOOTH_KEY, "").strip()
        if not key:
            if model_code in CLOUD_KEY_MODEL_CODES:
                return None, {CONF_BLUETOOTH_KEY: "key_required"}
            return None, {}
        try:
            decode_bluetooth_key(key)
        except ValueError:
            return None, {CONF_BLUETOOTH_KEY: "invalid_key"}
        return key, {}

    def _show_key_form(self, step_id: str, errors: dict[str, str]) -> ConfigFlowResult:
        return self.async_show_form(
            step_id=step_id,
            data_schema=vol.Schema({
                vol.Optional(CONF_BLUETOOTH_KEY): TextSelector(
                    TextSelectorConfig(type=TextSelectorType.PASSWORD)
                )
            }),
            errors=errors,
        )
