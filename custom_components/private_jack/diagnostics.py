"""Diagnostics download for Private Jack, without anything that identifies the station."""

from typing import Any

from homeassistant.components.diagnostics import REDACTED, async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import (
    CONF_BLUETOOTH_KEY,
    CONF_DEVICE_ADDRESS,
    CONF_DEVICE_NAME,
    CONF_DEVICE_SN,
    CONF_ENCRYPTION_KEY,
    DOMAIN,
)
from .coordinator import JackeryBleCoordinator

PRIVATE_DATA = {
    CONF_BLUETOOTH_KEY, CONF_DEVICE_ADDRESS, CONF_DEVICE_NAME, CONF_DEVICE_SN, CONF_ENCRYPTION_KEY,
}


def _clean_status(value: Any, key: str = "") -> Any:
    """Keep numbers only. Text can be a Wi-Fi name, address or serial number."""
    if isinstance(value, dict):
        return {k: _clean_status(v, str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [_clean_status(v, key) for v in value]
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and not key.lower().endswith(("sn", "id", "mac")):
        return value
    return REDACTED


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry, including one that failed to set up."""

    def clean_text(text: str | None) -> str | None:
        for key in PRIVATE_DATA:
            if text and (private := entry.data.get(key)):
                text = text.replace(str(private), REDACTED)
        return text

    result: dict[str, Any] = {
        "entry": async_redact_data(dict(entry.data), PRIVATE_DATA),
        "state": entry.state.value,
        "setup_error": clean_text(entry.reason),
    }
    coordinator: JackeryBleCoordinator | None = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if coordinator is None:
        return result
    client = coordinator.client
    return {
        **result,
        "encryption": type(client.encryption).__name__ if client else None,
        "detected_encryption": client.get_detected_encryption_type() if client else None,
        "decryption_failed": client.decryption_failed if client else None,
        "connected": client.is_connected if client else False,
        "last_update_success": coordinator.last_update_success,
        "failed_polls": coordinator.failed_polls,
        "last_error": clean_text(coordinator.last_error),
        "status": _clean_status(coordinator.data),
    }
