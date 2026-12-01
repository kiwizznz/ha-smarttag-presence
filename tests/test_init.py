"""The tracker and its entities, fed through Home Assistant's real Bluetooth manager."""

from __future__ import annotations

import json
from collections.abc import Generator
from datetime import timedelta
from unittest.mock import patch

import pytest
from bleak.backends.device import BLEDevice
from bluetooth_data_tools import monotonic_time_coarse
from habluetooth import get_manager
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import restore_state as rs
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
    mock_restore_cache,
)

from custom_components.smarttag_presence.const import DOMAIN, SERVICE_DATA_UUID
from custom_components.smarttag_presence.diagnostics import (
    async_get_config_entry_diagnostics,
)

from .conftest import (
    ADVERT_HEX,
    ADVERT_TIME,
    DEVICE_ID,
    IV,
    KEY,
    OTHER_POOL_ADVERT_HEX,
    RESET_CLOCK_ADVERT_HEX,
    RESET_CLOCK_OLDER_ADVERT_HEX,
    SEED,
)

pytestmark = pytest.mark.usefixtures("ha_ready")

PRESENCE = "binary_sensor.car_tag"
BATTERY_LOW = "binary_sensor.car_tag_battery"
BATTERY_LEVEL = "sensor.car_tag_battery_level"
HEARD_BY = "sensor.car_tag_heard_by"
TAG_STATE = "sensor.car_tag_tag_state"
LAST_SEEN = "sensor.car_tag_last_seen"
SIGNAL = "sensor.car_tag_signal_strength"

GARAGE_PROXY = "AA:BB:CC:11:22:33"
OTHER_POOL_ADVERT = OTHER_POOL_ADVERT_HEX
STRANGER_ADVERT = "12cc6e030102030405060708c500000000000000"


class Clock:
    """Stands in for the tracker's monotonic clock and its wall clock."""

    def __init__(self) -> None:
        self.now = monotonic_time_coarse()
        self.wall = float(ADVERT_TIME)

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Generator[Clock]:
    fake = Clock()
    with (
        patch("custom_components.smarttag_presence.tracker.monotonic_time_coarse", fake),
        patch("custom_components.smarttag_presence.tracker._wall_time", lambda: fake.wall),
    ):
        yield fake


def inject(
    clock: Clock,
    payload_hex: str,
    *,
    address: str = "4A:00:00:00:00:01",
    rssi: int = -48,
    source: str = GARAGE_PROXY,
) -> None:
    info = BluetoothServiceInfoBleak(
        name=address,
        address=address,
        rssi=rssi,
        manufacturer_data={},
        service_data={SERVICE_DATA_UUID: bytes.fromhex(payload_hex)},
        service_uuids=[SERVICE_DATA_UUID],
        source=source,
        device=BLEDevice(address, None, {}),
        advertisement=None,
        connectable=False,
        time=clock.now,
        tx_power=None,
    )
    get_manager().scanner_adv_received(info)


async def tick(hass: HomeAssistant, clock: Clock, seconds: float) -> None:
    """Move the clocks forward so the tracker refreshes."""
    clock.now += seconds
    clock.wall += seconds
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=seconds))
    await hass.async_block_till_done()


@pytest.fixture
async def entry(hass: HomeAssistant, clock: Clock) -> MockConfigEntry:
    # Put the proxy in a "Garage" area, so "heard by" reports the area name.
    area = ar.async_get(hass).async_create("Garage")
    proxy_entry = MockConfigEntry(domain="esphome")
    proxy_entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=proxy_entry.entry_id,
        connections={(dr.CONNECTION_BLUETOOTH, GARAGE_PROXY)},
        name="Garage proxy",
    )
    dr.async_get(hass).async_update_device(device.id, area_id=area.id)

    tag_entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=DEVICE_ID,
        title="Car tag",
        data={
            "device_id": DEVICE_ID,
            "encryption_key": KEY,
            "privacy_id_seed": SEED,
            "privacy_id_iv": IV,
            "pool_size": 2000,
        },
        options={"away_after": 600},
    )
    tag_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(tag_entry.entry_id)
    await hass.async_block_till_done()
    return tag_entry


async def test_tag_heard(hass: HomeAssistant, clock: Clock, entry: MockConfigEntry) -> None:
    assert hass.states.get(PRESENCE).state == STATE_OFF
    assert hass.states.get(BATTERY_LEVEL).state == STATE_UNAVAILABLE

    inject(clock, ADVERT_HEX)
    await hass.async_block_till_done()

    assert hass.states.get(PRESENCE).state == STATE_ON
    assert hass.states.get(PRESENCE).attributes["heard_by"] == "Garage"
    assert hass.states.get(BATTERY_LEVEL).state == "low"
    assert hass.states.get(BATTERY_LOW).state == STATE_ON
    assert hass.states.get(TAG_STATE).state == "lost"
    assert hass.states.get(HEARD_BY).state == "Garage"
    assert hass.states.get(HEARD_BY).attributes["scanner"] == GARAGE_PROXY
    assert hass.states.get(LAST_SEEN).state not in (STATE_UNAVAILABLE, "unknown")

    # Signal strength changes constantly, so it starts disabled.
    assert er.async_get(hass).async_get(SIGNAL).disabled_by is er.RegistryEntryDisabler.INTEGRATION


async def test_replayed_old_advert_ignored(
    hass: HomeAssistant, clock: Clock, entry: MockConfigEntry
) -> None:
    clock.wall += 3 * 3600  # a genuine advert, played back three hours after it was recorded
    inject(clock, ADVERT_HEX)
    await hass.async_block_till_done()
    await tick(hass, clock, 31)
    assert hass.states.get(PRESENCE).state == STATE_OFF
    assert entry.runtime_data.stale_adverts > 0


async def test_tag_with_reset_clock(
    hass: HomeAssistant, clock: Clock, entry: MockConfigEntry
) -> None:
    """After a battery change the tag's clock reads 2020; it still counts as present."""
    inject(clock, RESET_CLOCK_ADVERT_HEX)
    await hass.async_block_till_done()
    assert hass.states.get(PRESENCE).state == STATE_ON
    assert hass.states.get(BATTERY_LEVEL).state == "full"

    await tick(hass, clock, 620)
    assert hass.states.get(PRESENCE).state == STATE_OFF

    # A recording from earlier on that unset clock is rejected...
    inject(clock, RESET_CLOCK_OLDER_ADVERT_HEX, address="5C:00:00:00:00:03")
    await hass.async_block_till_done()
    await tick(hass, clock, 31)
    assert hass.states.get(PRESENCE).state == STATE_OFF
    assert entry.runtime_data.stale_adverts >= 1  # counted at each re-check of HA's history

    # ...while the tag itself, back in range, is accepted.
    inject(clock, RESET_CLOCK_ADVERT_HEX, address="5C:00:00:00:00:04")
    await hass.async_block_till_done()
    assert hass.states.get(PRESENCE).state == STATE_ON


async def test_forged_signature_ignored(
    hass: HomeAssistant, clock: Clock, entry: MockConfigEntry
) -> None:
    inject(clock, ADVERT_HEX[:32] + "00000000")  # a real ID from the pool, but not signed
    await hass.async_block_till_done()
    await tick(hass, clock, 31)
    assert hass.states.get(PRESENCE).state == STATE_OFF


async def test_other_tags_ignored(hass: HomeAssistant, clock: Clock, entry: MockConfigEntry) -> None:
    inject(clock, STRANGER_ADVERT)
    await hass.async_block_till_done()
    await tick(hass, clock, 31)
    assert hass.states.get(PRESENCE).state == STATE_OFF
    assert hass.states.get(BATTERY_LEVEL).state == STATE_UNAVAILABLE


async def test_away_after_timeout(hass: HomeAssistant, clock: Clock, entry: MockConfigEntry) -> None:
    inject(clock, ADVERT_HEX)
    await hass.async_block_till_done()
    await tick(hass, clock, 590)
    assert hass.states.get(PRESENCE).state == STATE_ON

    await tick(hass, clock, 30)
    assert hass.states.get(PRESENCE).state == STATE_OFF
    # Where it was heard only makes sense while it is here; the battery level is kept.
    assert hass.states.get(HEARD_BY).state == STATE_UNAVAILABLE
    assert hass.states.get(BATTERY_LEVEL).state == "low"

    # Back in range with a new address and a different ID from its pool.
    inject(clock, OTHER_POOL_ADVERT, address="5B:00:00:00:00:02")
    await hass.async_block_till_done()
    assert hass.states.get(PRESENCE).state == STATE_ON
    assert hass.states.get(BATTERY_LEVEL).state == "medium"
    assert hass.states.get(TAG_STATE).state == "premature_lost"


def restore_cache(hass: HomeAssistant, state: State) -> None:
    """mock_restore_cache, also for HA 2026.11+, which renamed RestoreStateData.last_states."""
    mock_restore_cache(hass, [state])
    data = hass.data[rs.DATA_RESTORE_STATE]
    if hasattr(data, "last_states_by_entity_registry_id"):
        # 2026.11+ keys restored states by entity registry id once the entity has one.
        entry = er.async_get(hass).async_get_or_create(
            "binary_sensor", DOMAIN, f"{DEVICE_ID}_presence", suggested_object_id="car_tag"
        )
        assert entry.entity_id == state.entity_id
        data.last_states_by_entity_registry_id = {entry.id: data.last_states[state.entity_id]}


async def test_restored_state_held_during_startup(hass: HomeAssistant, clock: Clock) -> None:
    restore_cache(hass, State(PRESENCE, STATE_ON))
    tag_entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=DEVICE_ID,
        title="Car tag",
        data={"encryption_key": KEY, "privacy_id_seed": SEED, "privacy_id_iv": IV},
        options={"away_after": 600},
    )
    tag_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(tag_entry.entry_id)
    await hass.async_block_till_done()

    # Scanners haven't reported yet: keep the restored "home" rather than flashing "away".
    assert hass.states.get(PRESENCE).state == STATE_ON
    await tick(hass, clock, 121)
    assert hass.states.get(PRESENCE).state == STATE_OFF


async def test_diagnostics_hide_keys(
    hass: HomeAssistant, clock: Clock, entry: MockConfigEntry
) -> None:
    inject(clock, ADVERT_HEX)
    await hass.async_block_till_done()
    diag = await async_get_config_entry_diagnostics(hass, entry)
    text = json.dumps(diag, default=str)
    for secret in (KEY, SEED, IV):
        assert secret not in text
    assert diag["present"] is True
    assert diag["sighting"]["battery"] == "low"
    assert diag["sighting"]["privacy_id_in_pool"] is True
    assert diag["stale_adverts_rejected"] == 0


async def test_unload(hass: HomeAssistant, clock: Clock, entry: MockConfigEntry) -> None:
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED
