"""Sensor platform for Private Jack integration."""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components import bluetooth
from homeassistant.components.sensor import (
    RestoreSensor,
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    PERCENTAGE,
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    EntityCategory,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfFrequency,
    UnitOfPower,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, CONF_DEVICE_ADDRESS, CONF_DEVICE_NAME
from .coordinator import JackeryBleCoordinator
from .entity import add_reported_entities

_LOGGER = logging.getLogger(__name__)

# Sensors shared by both portable and box devices
COMMON_SENSOR_DESCRIPTIONS: list[SensorEntityDescription] = [
    SensorEntityDescription(
        key="rb",
        translation_key="battery_level",
        native_unit_of_measurement=PERCENTAGE,
        device_class=SensorDeviceClass.BATTERY,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SensorEntityDescription(
        key="ip",
        translation_key="total_input_power",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SensorEntityDescription(
        key="op",
        translation_key="total_output_power",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
    ),
]

# Sensors only for portable devices
PORTABLE_SENSOR_DESCRIPTIONS: list[SensorEntityDescription] = [
    SensorEntityDescription(
        key="bt",
        translation_key="battery_temperature",
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SensorEntityDescription(
        key="acip",
        translation_key="ac_input_power",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SensorEntityDescription(
        key="acps",
        translation_key="ac_output_power",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SensorEntityDescription(
        key="cip",
        translation_key="dc_solar_input_power",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SensorEntityDescription(
        key="_solar_input",
        translation_key="solar_input_power",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SensorEntityDescription(
        key="acov",
        translation_key="ac_output_voltage",
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        device_class=SensorDeviceClass.VOLTAGE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SensorEntityDescription(
        key="acohz",
        translation_key="ac_output_frequency",
        native_unit_of_measurement=UnitOfFrequency.HERTZ,
        device_class=SensorDeviceClass.FREQUENCY,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SensorEntityDescription(
        key="pm",
        translation_key="energy_saving",
        native_unit_of_measurement=UnitOfTime.MINUTES,
        icon="mdi:timer-outline",
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SensorEntityDescription(
        key="ec",
        translation_key="error_code",
        icon="mdi:alert-circle-outline",
    ),
]

# Sensors only for box (stationary) devices
BOX_SENSOR_DESCRIPTIONS: list[SensorEntityDescription] = [
    SensorEntityDescription(
        key="ds",
        translation_key="solar_input_power",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SensorEntityDescription(
        key="dh",
        translation_key="high_pv_input_power",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SensorEntityDescription(
        key="de",
        translation_key="grid_input_power",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SensorEntityDescription(
        key="dg",
        translation_key="generator_input_power",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
    ),
]

# Keys that need value transformation
VALUE_TRANSFORMS = {
    "bt": lambda v: round(v / 10.0, 1) if v else 0.0,
    "acov": lambda v: round(v / 10.0, 1) if v else 0.0,
}


def _solar_input(data: dict[str, Any]) -> int | None:
    """Return the input power that doesn't come from AC."""
    total, ac = data.get("ip"), data.get("acip")
    return None if total is None or ac is None else max(total - ac, 0)


@dataclass(frozen=True, kw_only=True)
class JackeryEnergySensorEntityDescription(SensorEntityDescription):
    """Describes an energy total calculated from a power reading."""

    power_fn: Callable[[dict[str, Any]], float | None]
    device_class: SensorDeviceClass = SensorDeviceClass.ENERGY
    state_class: SensorStateClass = SensorStateClass.TOTAL_INCREASING
    native_unit_of_measurement: str = UnitOfEnergy.KILO_WATT_HOUR
    suggested_display_precision: int = 2


ENERGY_SENSOR_DESCRIPTIONS: list[JackeryEnergySensorEntityDescription] = [
    JackeryEnergySensorEntityDescription(
        key="input_energy", translation_key="input_energy", power_fn=lambda data: data.get("ip"),
    ),
    JackeryEnergySensorEntityDescription(
        key="output_energy", translation_key="output_energy", power_fn=lambda data: data.get("op"),
    ),
    JackeryEnergySensorEntityDescription(
        key="solar_energy", translation_key="solar_energy", power_fn=_solar_input,
    ),
]

# Longer gaps between readings are left out of the totals instead of being guessed.
MAX_ENERGY_GAP = 300


_PORTABLE_KEYS = {d.key for d in PORTABLE_SENSOR_DESCRIPTIONS}
_BOX_KEYS = {d.key for d in BOX_SENSOR_DESCRIPTIONS}

ALL_SENSOR_DESCRIPTIONS = (
    COMMON_SENSOR_DESCRIPTIONS
    + PORTABLE_SENSOR_DESCRIPTIONS
    + BOX_SENSOR_DESCRIPTIONS
)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Private Jack sensors from a config entry."""
    coordinator: JackeryBleCoordinator = hass.data[DOMAIN][config_entry.entry_id]

    # Determine which keys are non-native to this device type
    if coordinator.device_type == "box":
        disabled_keys = _PORTABLE_KEYS
    else:
        disabled_keys = _BOX_KEYS

    def is_reported(description: SensorEntityDescription, data: dict[str, Any]) -> bool:
        if isinstance(description, JackeryEnergySensorEntityDescription):
            return description.power_fn(data) is not None
        if description.key == "_solar_input":
            return _solar_input(data) is not None
        return data.get(description.key) is not None

    def create(description: SensorEntityDescription) -> SensorEntity:
        if isinstance(description, JackeryEnergySensorEntityDescription):
            return JackeryBleEnergySensor(coordinator, description, config_entry)
        return JackeryBleSensor(
            coordinator, description, config_entry,
            enabled_default=description.key not in disabled_keys,
        )

    async_add_entities([JackeryBleSignalSensor(coordinator, config_entry)])
    add_reported_entities(
        coordinator, config_entry, async_add_entities,
        [*ALL_SENSOR_DESCRIPTIONS, *ENERGY_SENSOR_DESCRIPTIONS], is_reported, create,
    )


class JackeryBleSensor(CoordinatorEntity[JackeryBleCoordinator], SensorEntity):
    """Representation of a Jackery BLE sensor."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: JackeryBleCoordinator,
        description: SensorEntityDescription,
        config_entry: ConfigEntry,
        enabled_default: bool = True,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_entity_registry_enabled_default = enabled_default
        self._attr_unique_id = (
            f"{config_entry.data[CONF_DEVICE_ADDRESS]}_{description.key}"
        )
        self._attr_device_info = {
            "identifiers": {(DOMAIN, config_entry.data[CONF_DEVICE_ADDRESS])},
            "name": config_entry.data.get(CONF_DEVICE_NAME, "Jackery"),
            "manufacturer": "Jackery",
            "model": f"Model {coordinator.model_code}" if coordinator.model_code else "Unknown",
        }

    @property
    def native_value(self) -> Any:
        """Return the sensor value."""
        if self.coordinator.data is None:
            return None
        key = self.entity_description.key
        # Computed sensor: solar input = total input - AC input
        if key == "_solar_input":
            return _solar_input(self.coordinator.data)
        value = self.coordinator.data.get(key)
        if value is None:
            return None
        transform = VALUE_TRANSFORMS.get(key)
        if transform:
            return transform(value)
        return value

    @property
    def available(self) -> bool:
        """Return True if entity is available."""
        return self.coordinator.last_update_success and self.coordinator.data is not None


class JackeryBleEnergySensor(JackeryBleSensor, RestoreSensor):
    """Energy total, added up from the power at each reading."""

    entity_description: JackeryEnergySensorEntityDescription

    def __init__(
        self,
        coordinator: JackeryBleCoordinator,
        description: JackeryEnergySensorEntityDescription,
        config_entry: ConfigEntry,
    ) -> None:
        super().__init__(coordinator, description, config_entry)
        self._energy = 0.0
        self._last_reading: float | None = None
        self._last_power: float | None = None

    async def async_added_to_hass(self) -> None:
        """Continue from the total before the restart."""
        await super().async_added_to_hass()
        last = await self.async_get_last_sensor_data()
        if last is not None and last.native_value is not None:
            self._energy = float(last.native_value)
        self._add_reading()

    def _add_reading(self) -> None:
        reading = self.coordinator.last_reading
        # Kept values from before a dropout are not a new reading.
        if reading is None or reading == self._last_reading or self.coordinator.data is None:
            return
        power = self.entity_description.power_fn(self.coordinator.data)
        if power is not None and self._last_power is not None:
            seconds = reading - self._last_reading
            if seconds <= MAX_ENERGY_GAP:
                self._energy += (power + self._last_power) / 2 * seconds / 3_600_000
        self._last_reading = reading
        self._last_power = power

    @callback
    def _handle_coordinator_update(self) -> None:
        self._add_reading()
        super()._handle_coordinator_update()

    @property
    def native_value(self) -> float:
        """Return the total in kWh."""
        return round(self._energy, 6)


def _connected_via(address: str) -> str | None:
    """Return the source (adapter or proxy MAC) holding the BLE connection, if known."""
    # habluetooth exposes connection-slot allocations only through its manager; guard the
    # lookup so an internal API change can never break the sensor platform.
    try:
        from habluetooth import get_manager

        for allocation in get_manager().async_current_allocations() or []:
            if address in (allocation.allocated or []):
                return allocation.source
    except Exception:  # noqa: BLE001
        return None
    return None


class JackeryBleSignalSensor(CoordinatorEntity[JackeryBleCoordinator], SensorEntity):
    """Bluetooth signal strength of the device, as heard by Home Assistant's radios.

    A connected Jackery stops advertising, and Home Assistant drops it from each radio's
    advertisement history a few minutes later, so the readings taken at the last
    (re)connect are cached and reported while the device keeps responding.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "bluetooth_signal"
    _attr_device_class = SensorDeviceClass.SIGNAL_STRENGTH
    _attr_native_unit_of_measurement = SIGNAL_STRENGTH_DECIBELS_MILLIWATT
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False

    def __init__(
        self, coordinator: JackeryBleCoordinator, config_entry: ConfigEntry
    ) -> None:
        super().__init__(coordinator)
        self._address = config_entry.data[CONF_DEVICE_ADDRESS]
        self._attr_unique_id = f"{self._address}_bluetooth_signal"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, self._address)},
            "name": config_entry.data.get(CONF_DEVICE_NAME, "Jackery"),
            "manufacturer": "Jackery",
            "model": f"Model {coordinator.model_code}" if coordinator.model_code else "Unknown",
        }
        self._per_source: dict[str, int] = {}

    def _rssi_by_source(self) -> dict[str, int]:
        """Return RSSI per radio, refreshed when a new advertisement is heard."""
        if self.hass is not None:
            fresh = {
                device.scanner.name: device.advertisement.rssi
                for device in bluetooth.async_scanner_devices_by_address(
                    self.hass, self._address, connectable=True
                )
                if isinstance(device.advertisement.rssi, int)
                and device.advertisement.rssi > -127
            }
            # Radios expire the device one at a time; a subset of the snapshot is not news.
            if fresh and not fresh.items() <= self._per_source.items():
                self._per_source = fresh
        return self._per_source

    @property
    def native_value(self) -> int | None:
        """Return the strongest RSSI any radio last heard from the device."""
        per_source = self._rssi_by_source()
        return max(per_source.values()) if per_source else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return which radio heard the device best and which one holds the link."""
        per_source = self._rssi_by_source()
        if not per_source:
            return None
        via = _connected_via(self._address)
        scanner = bluetooth.async_scanner_by_source(self.hass, via) if via else None
        return {
            "best_source": max(per_source, key=per_source.get),
            "connected_via": scanner.name if scanner else via,
            "rssi_by_source": per_source,
        }

    @property
    def available(self) -> bool:
        """Return True while the device responds and a reading exists."""
        return (
            self.coordinator.last_update_success
            and self.coordinator.data is not None
            and bool(self._rssi_by_source())
        )
