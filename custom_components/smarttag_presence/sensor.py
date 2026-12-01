"""Battery, location and diagnostic sensors for a SmartTag."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import SIGNAL_STRENGTH_DECIBELS_MILLIWATT, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import SmartTagConfigEntry
from .entity import SmartTagEntity
from .tagcrypto import BATTERY_LEVELS, TAG_STATES
from .tracker import TagTracker


@dataclass(frozen=True, kw_only=True)
class SmartTagSensorDescription(SensorEntityDescription):
    value_fn: Callable[[TagTracker], str | int | datetime | None]
    # False: the value only means something while the tag is in range.
    keep_when_away: bool = True


def _last_seen(tracker: TagTracker) -> datetime | None:
    # Minute resolution, so the state changes at most once a minute.
    if (seen := tracker.last_seen) is None:
        return None
    return seen.replace(second=0, microsecond=0)


SENSORS: tuple[SmartTagSensorDescription, ...] = (
    SmartTagSensorDescription(
        key="battery_level",
        translation_key="battery_level",
        device_class=SensorDeviceClass.ENUM,
        options=list(BATTERY_LEVELS),
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda t: t.sighting.advert.battery_level if t.sighting else None,
    ),
    SmartTagSensorDescription(
        key="heard_by",
        translation_key="heard_by",
        value_fn=lambda t: t.sighting.place if t.sighting else None,
        keep_when_away=False,
    ),
    SmartTagSensorDescription(
        key="signal_strength",
        device_class=SensorDeviceClass.SIGNAL_STRENGTH,
        native_unit_of_measurement=SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda t: t.sighting.rssi if t.sighting else None,
        keep_when_away=False,
    ),
    SmartTagSensorDescription(
        key="tag_state",
        translation_key="tag_state",
        device_class=SensorDeviceClass.ENUM,
        options=[*TAG_STATES.values(), "unknown"],
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda t: t.sighting.advert.state_name if t.sighting else None,
    ),
    SmartTagSensorDescription(
        key="last_seen",
        translation_key="last_seen",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_last_seen,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SmartTagConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities(SmartTagSensor(entry, description) for description in SENSORS)


class SmartTagSensor(SmartTagEntity, SensorEntity):
    entity_description: SmartTagSensorDescription

    @property
    def available(self) -> bool:
        if self.tracker.sighting is None:
            return False
        return self.entity_description.keep_when_away or self.tracker.present

    @property
    def native_value(self) -> str | int | datetime | None:
        return self.entity_description.value_fn(self.tracker)

    @property
    def extra_state_attributes(self) -> dict[str, object] | None:
        if self.entity_description.key != "heard_by" or self.tracker.sighting is None:
            return None
        sighting = self.tracker.sighting
        return {"scanner": sighting.scanner, "area": sighting.area}
