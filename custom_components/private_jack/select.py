"""Select platform for Private Jack integration."""

import logging
from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    BATTERY_SAVE_OPTIONS,
    CHARGE_MODE_OPTIONS,
    CONF_DEVICE_ADDRESS,
    CONF_DEVICE_NAME,
    DOMAIN,
    LIGHT_MODE_OPTIONS,
    TIMER_OPTIONS,
)
from .coordinator import JackeryBleCoordinator
from .entity import add_reported_entities
from .lib.commands import CommandBuilder

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, kw_only=True)
class JackerySelectEntityDescription(SelectEntityDescription):
    """Describes a Jackery select entity."""

    state_key: str
    options_map: dict[str, int]
    command_fn: Callable[[CommandBuilder, int], str]
    confirm_from_status: bool = False

    def supported(self, data: dict | None) -> bool:
        """Only expose a confirmed setting when the station reports its value."""
        return not self.confirm_from_status or (
            data is not None and type(data.get(self.state_key)) is int
        )


SELECT_DESCRIPTIONS: list[JackerySelectEntityDescription] = [
    JackerySelectEntityDescription(
        key="light_mode",
        translation_key="light_mode",
        icon="mdi:flashlight",
        state_key="lm",
        options_map=LIGHT_MODE_OPTIONS,
        command_fn=lambda cb, val: cb.set_light_mode(val),
    ),
    JackerySelectEntityDescription(
        key="charge_mode",
        translation_key="charge_mode",
        icon="mdi:battery-charging-outline",
        state_key="cs",
        options_map=CHARGE_MODE_OPTIONS,
        command_fn=lambda cb, val: cb.set_charge_model(val),
    ),
    JackerySelectEntityDescription(
        key="battery_save",
        translation_key="battery_save",
        icon="mdi:battery-heart-variant",
        state_key="lps",
        options_map=BATTERY_SAVE_OPTIONS,
        command_fn=lambda cb, val: cb.set_battery_model(val),
    ),
    JackerySelectEntityDescription(
        key="energy_saving",
        translation_key="energy_saving",
        icon="mdi:timer-outline",
        state_key="pm",
        options_map=TIMER_OPTIONS,
        command_fn=lambda cb, val: cb.set_power_mode(val),
    ),
    JackerySelectEntityDescription(
        key="auto_power_off",
        translation_key="auto_power_off",
        icon="mdi:timer-off-outline",
        state_key="ast",
        options_map=TIMER_OPTIONS,
        command_fn=lambda cb, val: cb.set_auto_power_off(val),
        confirm_from_status=True,
    ),
]


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Private Jack selects from a config entry."""
    coordinator: JackeryBleCoordinator = hass.data[DOMAIN][config_entry.entry_id]

    add_reported_entities(
        coordinator, config_entry, async_add_entities, SELECT_DESCRIPTIONS,
        lambda description, data: (
            data.get(description.state_key) is not None and description.supported(data)
        ),
        lambda description: JackeryBleSelect(coordinator, description, config_entry),
    )


class JackeryBleSelect(CoordinatorEntity[JackeryBleCoordinator], SelectEntity):
    """Representation of a Jackery BLE select."""

    entity_description: JackerySelectEntityDescription
    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: JackeryBleCoordinator,
        description: JackerySelectEntityDescription,
        config_entry: ConfigEntry,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = (
            f"{config_entry.data[CONF_DEVICE_ADDRESS]}_{description.key}"
        )
        self._attr_device_info = {
            "identifiers": {(DOMAIN, config_entry.data[CONF_DEVICE_ADDRESS])},
            "name": config_entry.data.get(CONF_DEVICE_NAME, "Jackery"),
            "manufacturer": "Jackery",
            "model": f"Model {coordinator.model_code}" if coordinator.model_code else "Unknown",
        }
        self._attr_options = list(description.options_map.keys())
        # Build reverse map (int value -> option label)
        self._value_to_option = {v: k for k, v in description.options_map.items()}

    @property
    def current_option(self) -> str | None:
        """Return the current selected option."""
        if self.coordinator.data is None or not self.entity_description.supported(self.coordinator.data):
            return None
        value = self.coordinator.data.get(self.entity_description.state_key)
        if value is None:
            return None
        return self._value_to_option.get(value)

    @property
    def available(self) -> bool:
        data = self.coordinator.data
        return (
            self.coordinator.last_update_success
            and data is not None
            and self.entity_description.supported(data)
        )

    async def async_select_option(self, option: str) -> None:
        """Change the selected option."""
        value = self.entity_description.options_map.get(option)
        if value is None:
            _LOGGER.warning("Unknown option: %s", option)
            return
        cmd = self.entity_description.command_fn(
            self.coordinator.command_builder, value
        )
        if self.entity_description.confirm_from_status:
            if not self.available or not await self.coordinator.send_control_command(
                cmd, expected_state=(self.entity_description.state_key, value)
            ):
                raise HomeAssistantError(
                    translation_domain=DOMAIN, translation_key="auto_power_off_unconfirmed"
                )
            return
        await self.coordinator.send_control_command(
            cmd, new_state=(self.entity_description.state_key, value)
        )
