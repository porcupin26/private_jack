"""Shared entity setup for Private Jack."""

from collections.abc import Callable, Iterable
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import callback
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import JackeryBleCoordinator


def add_reported_entities[T](
    coordinator: JackeryBleCoordinator,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
    descriptions: Iterable[T],
    is_reported: Callable[[T, dict[str, Any]], bool],
    create: Callable[[T], Entity],
) -> None:
    """Add the entities the station reports a value for, now or in a later status."""
    pending = list(descriptions)

    @callback
    def add_new() -> None:
        data = coordinator.data or {}
        found = [description for description in pending if is_reported(description, data)]
        if found:
            pending[:] = [description for description in pending if description not in found]
            async_add_entities([create(description) for description in found])

    add_new()
    if pending:
        config_entry.async_on_unload(coordinator.async_add_listener(add_new))
