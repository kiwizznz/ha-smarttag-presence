"""SmartTag Presence: follow Samsung SmartTags through Home Assistant's Bluetooth proxies."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryError

from .const import (
    CONF_AWAY_AFTER,
    CONF_ENCRYPTION_KEY,
    CONF_POOL_SIZE,
    CONF_PRIVACY_ID_IV,
    CONF_PRIVACY_ID_SEED,
    DEFAULT_AWAY_AFTER,
    DOMAIN,
)
from .tagcrypto import InvalidTagKeys, TagKeys, TagMatcher
from .tracker import TagTracker

PLATFORMS = [Platform.BINARY_SENSOR, Platform.SENSOR]

type SmartTagConfigEntry = ConfigEntry[TagTracker]


async def async_setup_entry(hass: HomeAssistant, entry: SmartTagConfigEntry) -> bool:
    """Set up one tag."""
    try:
        keys = TagKeys.from_strings(
            entry.data[CONF_ENCRYPTION_KEY],
            entry.data[CONF_PRIVACY_ID_SEED],
            entry.data[CONF_PRIVACY_ID_IV],
            entry.data.get(CONF_POOL_SIZE),
        )
    except InvalidTagKeys as err:
        raise ConfigEntryError(
            translation_domain=DOMAIN,
            translation_key="invalid_stored_keys",
            translation_placeholders={"error": str(err)},
        ) from err

    # Building the ID pool is 2000 AES operations, so keep it off the event loop.
    matcher = await hass.async_add_executor_job(TagMatcher, keys)
    tracker = TagTracker(
        hass, matcher, entry.options.get(CONF_AWAY_AFTER, DEFAULT_AWAY_AFTER), entry.title
    )
    entry.runtime_data = tracker

    # Read Bluetooth history before the entities exist, so they start with the right state.
    tracker.async_start()
    entry.async_on_unload(tracker.async_stop)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: SmartTagConfigEntry) -> bool:
    """Unload one tag."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_options_updated(hass: HomeAssistant, entry: SmartTagConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)
