"""Diagnostics for SmartTag Presence, with the tag keys removed."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from . import SmartTagConfigEntry
from .const import CONF_ENCRYPTION_KEY, CONF_PRIVACY_ID_IV, CONF_PRIVACY_ID_SEED

TO_REDACT = {CONF_ENCRYPTION_KEY, CONF_PRIVACY_ID_SEED, CONF_PRIVACY_ID_IV}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: SmartTagConfigEntry
) -> dict[str, Any]:
    tracker = entry.runtime_data
    sighting = tracker.sighting
    return {
        "entry": {
            "title": entry.title,
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            "options": dict(entry.options),
        },
        "present": tracker.present,
        "last_seen": tracker.last_seen.isoformat() if tracker.last_seen else None,
        "heard_by": tracker.place.name if tracker.place else None,
        "stale_adverts_rejected": tracker.stale_adverts,
        "unset_clock_adverts_rejected": tracker.unset_clock_adverts,
        "sighting": None
        if sighting is None
        else {
            "address": sighting.address,
            "rssi": sighting.rssi,
            "scanner": sighting.place.scanner,
            "area": sighting.place.area,
            "state": sighting.advert.state_name,
            "battery": sighting.advert.battery_level,
            "uwb": sighting.advert.uwb,
            "e2e_encryption": sighting.advert.e2e_encryption,
            "region": sighting.advert.region,
            "aging_time": sighting.advert.aging_time,
            "tag_clock_unset": sighting.advert.clock_unset,
            "privacy_id_in_pool": tracker.matcher.in_pool(sighting.advert),
        },
    }
