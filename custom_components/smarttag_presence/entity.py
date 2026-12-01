"""Base entity for SmartTag Presence."""

from __future__ import annotations

from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity, EntityDescription

from . import SmartTagConfigEntry
from .const import DOMAIN
from .tracker import TagTracker


class SmartTagEntity(Entity):
    """An entity fed by one tag's tracker."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry: SmartTagConfigEntry, description: EntityDescription) -> None:
        self.entity_description = description
        self.tracker: TagTracker = entry.runtime_data
        self._attr_unique_id = f"{entry.unique_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, str(entry.unique_id))},
            name=entry.title,
            manufacturer="Samsung",
            model="Galaxy SmartTag",
        )

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.tracker.async_add_listener(self._handle_tracker_update))

    @callback
    def _handle_tracker_update(self) -> None:
        self.async_write_ha_state()
