"""Presence and low-battery sensors for a SmartTag."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import STATE_ON, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import SmartTagConfigEntry
from .entity import SmartTagEntity

PRESENCE = BinarySensorEntityDescription(
    key="presence",
    name=None,
    device_class=BinarySensorDeviceClass.PRESENCE,
)
BATTERY_LOW = BinarySensorEntityDescription(
    key="battery_low",
    device_class=BinarySensorDeviceClass.BATTERY,
    entity_category=EntityCategory.DIAGNOSTIC,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SmartTagConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities(
        [SmartTagPresence(entry, PRESENCE), SmartTagBatteryLow(entry, BATTERY_LOW)]
    )


class SmartTagPresence(SmartTagEntity, BinarySensorEntity, RestoreEntity):
    """On while any Bluetooth scanner has heard the tag within the away timeout."""

    _restored: bool | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (last := await self.async_get_last_state()) is not None:
            self._restored = last.state == STATE_ON

    @property
    def is_on(self) -> bool | None:
        if self.tracker.in_startup_grace and self._restored is not None:
            return self._restored
        return self.tracker.present

    @property
    def extra_state_attributes(self) -> dict[str, object] | None:
        # Only slow-changing values here, so the recorder doesn't log a row every refresh.
        if (sighting := self.tracker.sighting) is None:
            return None
        return {"heard_by": sighting.place}


class SmartTagBatteryLow(SmartTagEntity, BinarySensorEntity):
    """On when the tag reports a low or very low battery."""

    @property
    def available(self) -> bool:
        return self.tracker.sighting is not None

    @property
    def is_on(self) -> bool | None:
        if (sighting := self.tracker.sighting) is None:
            return None
        return sighting.advert.battery_level in ("very_low", "low")
