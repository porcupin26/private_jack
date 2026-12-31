"""DataUpdateCoordinator for Private Jack."""

import asyncio
import json
import logging
import time
from datetime import timedelta
from typing import Any, Optional

from bleak import BleakClient
from bleak_retry_connector import establish_connection

from homeassistant.components.bluetooth import async_ble_device_from_address
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    DOMAIN,
    CONF_DEVICE_ADDRESS,
    CONF_DEVICE_NAME,
    CONF_DEVICE_TYPE,
    CONF_ENCRYPTION_KEY,
    CONF_BLUETOOTH_KEY,
    CONF_MODEL_CODE,
    DEFAULT_UPDATE_INTERVAL,
    MAX_FAILED_POLLS,
)
from .lib.ble_client import JackeryBleClient, JackeryDevice
from .lib.commands import CLOUD_KEY_ACTIONS, ActionId, CloudKeyCommandBuilder, CommandBuilder
from .lib.crypto import uses_cloud_protocol
from .lib.parser import DeviceDataParser

_LOGGER = logging.getLogger(__name__)


class JackeryBleCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Coordinator that manages BLE connection and polling for a Jackery device."""

    def __init__(self, hass: HomeAssistant, config_data: dict) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"Jackery {config_data.get(CONF_DEVICE_NAME, 'Unknown')}",
            update_interval=timedelta(seconds=DEFAULT_UPDATE_INTERVAL),
        )
        self._address: str = config_data[CONF_DEVICE_ADDRESS]
        self._device_name: str = config_data.get(CONF_DEVICE_NAME, "Jackery")
        self._device_type: str = config_data.get(CONF_DEVICE_TYPE, "portable")
        self._encryption_key: Optional[str] = config_data.get(CONF_ENCRYPTION_KEY)
        self._model_code: Optional[int] = config_data.get(CONF_MODEL_CODE)

        self._client: Optional[JackeryBleClient] = None
        self._connect_lock = asyncio.Lock()
        self._control_lock = asyncio.Lock()
        self._bluetooth_key: Optional[str] = config_data.get(CONF_BLUETOOTH_KEY)
        self._command_builder = (
            CloudKeyCommandBuilder(self._device_type) if self.uses_cloud_protocol
            else CommandBuilder(self._device_type)
        )
        self._parser = DeviceDataParser(self._device_type)
        self._connected = False
        self.failed_polls = 0
        self.last_error: Optional[str] = None
        # When the current data was read; unchanged while old values are kept.
        self.last_reading: Optional[float] = None
        self._sent_states: dict[str, tuple[int, float]] = {}

    @property
    def device_name(self) -> str:
        return self._device_name

    @property
    def device_address(self) -> str:
        return self._address

    @property
    def device_type(self) -> str:
        return self._device_type

    @property
    def model_code(self) -> Optional[int]:
        return self._model_code

    @property
    def uses_cloud_protocol(self) -> bool:
        """Return True for newer stations, which report every setting they support."""
        return uses_cloud_protocol(self._bluetooth_key, self._model_code)

    @property
    def client(self) -> Optional[JackeryBleClient]:
        return self._client

    @property
    def command_builder(self) -> CommandBuilder:
        return self._command_builder

    async def _ensure_connected(self) -> bool:
        """Ensure BLE connection is active, reconnecting if needed."""
        async with self._connect_lock:
            if self._client and self._client.is_connected:
                return True
            return await self._connect()

    async def _connect(self) -> bool:
        """Set up a new client while holding the connect lock."""
        _LOGGER.debug("Connecting to %s (%s)", self._device_name, self._address)
        self._connected = False

        ble_device = async_ble_device_from_address(self.hass, self._address, connectable=True)
        if not ble_device:
            raise UpdateFailed(
                f"Device {self._device_name} ({self._address}) not found by HA Bluetooth"
            )

        jackery_client = JackeryBleClient(
            encryption_key=self._encryption_key,
            device_type=self._device_type,
            key_is_base64=True if self._encryption_key else False,
            model_code=self._model_code,
            bluetooth_key=self._bluetooth_key,
        )

        client = await establish_connection(
            BleakClient, ble_device, self._device_name
        )

        await jackery_client.connect_with_client(client, self._device_name, raise_on_error=True)

        self._client = jackery_client
        self._connected = True

        # Writes without a reply can't detect the cipher, so settle it before any are sent.
        if jackery_client.needs_encryption_detection:
            try:
                await jackery_client.send_command(self._command_builder.query_device_property())
            except Exception as e:
                _LOGGER.debug("Encryption detection failed: %s", e)

        # Sync time after connecting
        try:
            utc_offset = -time.timezone if time.daylight == 0 else -time.altzone
            cmd = self._command_builder.sync_time(utc_offset)
            await jackery_client.send_command(cmd, wait_response=False)
        except Exception as e:
            _LOGGER.debug("Time sync failed: %s", e)

        return True

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch data from the device, keeping the last values through short dropouts."""
        started = time.monotonic()
        try:
            data = await self._fetch_data()
        except UpdateFailed as err:
            self.failed_polls += 1
            self.last_error = str(err)
            if self.data is None or self.failed_polls >= MAX_FAILED_POLLS:
                raise
            _LOGGER.debug(
                "Poll failed (%d/%d), keeping the last values: %s",
                self.failed_polls, MAX_FAILED_POLLS, err,
            )
            return self.data
        self.failed_polls = 0
        self.last_error = None
        self.last_reading = time.monotonic()
        # A command sent during this poll may be newer than the status it returned.
        self._sent_states = {
            key: sent for key, sent in self._sent_states.items() if sent[1] >= started
        }
        return {**data, **{key: value for key, (value, _) in self._sent_states.items()}}

    async def _fetch_data(self) -> dict[str, Any]:
        """Read the status from the device."""
        try:
            await self._ensure_connected()
        except Exception as err:
            raise UpdateFailed(f"Connection failed: {err}") from err

        cmd = self._command_builder.query_device_property()

        try:
            responses = await self._client.send_command_collect_all(
                cmd, timeout=5.0, collect_time=2.0
            )
        except Exception as err:
            self._connected = False
            raise UpdateFailed(f"Communication error: {err}") from err

        if not responses and self._client.decryption_failed:
            raise UpdateFailed(
                "Could not decrypt the reply. Check the Bluetooth key" if self._bluetooth_key
                else "Could not decrypt the reply. This station may need a Bluetooth key"
            )
        if self.uses_cloud_protocol:
            # Changes are also pushed on their own; those alone are not a full status.
            status_action = CLOUD_KEY_ACTIONS[ActionId.DEVICE_PROPERTY]
            if not any(response.get("_actionId") == status_action for response in responses):
                raise UpdateFailed("No complete status from device")

        if not responses:
            raise UpdateFailed("No response from device")

        merged_data: dict[str, Any] = {}
        for response in responses:
            try:
                if isinstance(response, dict):
                    if "raw_hex" in response:
                        hex_data = response["raw_hex"]
                        ascii_data = bytes.fromhex(hex_data).decode('utf-8')
                        data = json.loads(ascii_data)
                        merged_data.update(data)
                    else:
                        # Filter out internal metadata keys
                        merged_data.update(
                            {k: v for k, v in response.items() if not k.startswith("_")}
                        )
                elif isinstance(response, str):
                    ascii_data = bytes.fromhex(response).decode('utf-8')
                    data = json.loads(ascii_data)
                    merged_data.update(data)
            except Exception as e:
                _LOGGER.debug("Parse error for response: %s", e)

        if not merged_data:
            raise UpdateFailed("Could not parse device response")

        _LOGGER.debug("Device data: %s", merged_data)
        return merged_data

    async def send_control_command(
        self,
        command_hex: str,
        *,
        new_state: tuple[str, int] | None = None,
        expected_state: tuple[str, int] | None = None,
    ) -> bool:
        """Send a control command.

        new_state is shown right away, until the next status replaces it. expected_state is
        confirmed against a fresh status instead.
        """
        try:
            # HA serializes polls; keep the next control write behind this one's readback.
            async with self._control_lock:
                try:
                    await self._ensure_connected()
                    await self._client.send_command(command_hex, wait_response=False)
                except Exception as err:
                    raise HomeAssistantError(
                        translation_domain=DOMAIN,
                        translation_key="control_send_failed",
                        translation_placeholders={"device": self.device_name},
                    ) from err

                if new_state is not None:
                    key, value = new_state
                    self._sent_states[key] = (value, time.monotonic())
                    if self.data is not None:
                        self.data = {**self.data, key: value}
                        self.async_update_listeners()

                await asyncio.sleep(0.5)
                if expected_state is not None:
                    # A debounced request can return before the next poll runs.
                    previous_data = self.data
                    await self.async_refresh()
                    key, expected = expected_state
                    if (
                        not self.last_update_success
                        or self.data is None
                        or self.data is previous_data
                    ):
                        return False
                    actual = self.data.get(key)
                    return type(actual) is int and actual == expected
                await self.async_request_refresh()
                return True
        except HomeAssistantError:
            raise
        except Exception as e:
            _LOGGER.error("Failed to refresh after sending command: %s", e)
            return False

    async def async_shutdown(self) -> None:
        """Stop polling and disconnect."""
        await super().async_shutdown()
        async with self._connect_lock:
            if self._client:
                await self._client.disconnect()
                self._client = None
                self._connected = False
