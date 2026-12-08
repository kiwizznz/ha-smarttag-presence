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
    SEED,
    STATE4_ADVERT_HEX,
    STATE5_ADVERT_HEX,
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


OFFICE_PROXY = "AA:BB:CC:44:55:66"


def add_proxy(hass: HomeAssistant, source: str, area_name: str) -> None:
    """Register a scanner device in an area, as ESPHome does for a Bluetooth proxy."""
    area = ar.async_get(hass).async_get_or_create(area_name)
    proxy_entry = MockConfigEntry(domain="esphome")
    proxy_entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=proxy_entry.entry_id,
        connections={(dr.CONNECTION_BLUETOOTH, source)},
        name=f"{area_name} proxy",
    )
    dr.async_get(hass).async_update_device(device.id, area_id=area.id)


async def setup_tag(hass: HomeAssistant) -> MockConfigEntry:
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


@pytest.fixture
async def entry(hass: HomeAssistant, clock: Clock) -> MockConfigEntry:
    # Put the proxies in areas, so "heard by" reports the area name.
    add_proxy(hass, GARAGE_PROXY, "Garage")
    add_proxy(hass, OFFICE_PROXY, "Office")
    return await setup_tag(hass)


def enable_entity(hass: HomeAssistant, domain: str, key: str, object_id: str) -> None:
    """Pre-create an enabled registry entry for an entity that is disabled by default."""
    er.async_get(hass).async_get_or_create(
        domain, DOMAIN, f"{DEVICE_ID}_{key}", suggested_object_id=object_id
    )


async def test_tag_heard(hass: HomeAssistant, clock: Clock, entry: MockConfigEntry) -> None:
    assert hass.states.get(PRESENCE).state == STATE_OFF
    assert hass.states.get(BATTERY_LEVEL).state == STATE_UNAVAILABLE

    inject(clock, ADVERT_HEX)
    await hass.async_block_till_done()

    assert hass.states.get(PRESENCE).state == STATE_ON
    # The room has its own sensor; keeping it off presence avoids a recorder row per change.
    assert "heard_by" not in hass.states.get(PRESENCE).attributes
    assert hass.states.get(BATTERY_LEVEL).state == "low"
    assert hass.states.get(BATTERY_LOW).state == STATE_ON
    assert hass.states.get(TAG_STATE).state == "lost"
    assert hass.states.get(HEARD_BY).state == "Garage"
    assert hass.states.get(HEARD_BY).attributes["scanner"] == GARAGE_PROXY

    # Signal strength and last seen change often, so they start disabled.
    for entity_id in (SIGNAL, LAST_SEEN):
        assert er.async_get(hass).async_get(entity_id).disabled_by is er.RegistryEntryDisabler.INTEGRATION


async def test_starts_with_history_and_no_flicker(hass: HomeAssistant, clock: Clock) -> None:
    """With the tag already in HA's history, entities start "on": no off/on blip, no replay burst."""
    add_proxy(hass, GARAGE_PROXY, "Garage")
    inject(clock, ADVERT_HEX)
    states: list[str] = []
    hass.bus.async_listen(
        "state_changed",
        lambda event: states.append(event.data["new_state"].state)
        if event.data["entity_id"] == PRESENCE and event.data["new_state"]
        else None,
    )
    await setup_tag(hass)
    assert states == [STATE_ON]


async def test_heard_by_waits_for_a_second_refresh(
    hass: HomeAssistant, clock: Clock, entry: MockConfigEntry
) -> None:
    inject(clock, ADVERT_HEX)
    await hass.async_block_till_done()
    assert hass.states.get(HEARD_BY).state == "Garage"

    # The tag's new address is first owned by the office proxy...
    clock.now += 1
    inject(clock, OTHER_POOL_ADVERT_HEX, address="5B:00:00:00:00:02", source=OFFICE_PROXY)
    await hass.async_block_till_done()
    await tick(hass, clock, 31)
    assert hass.states.get(HEARD_BY).state == "Garage"  # one refresh is not enough

    # ...and only once it is still there at the next refresh does Heard by move.
    await tick(hass, clock, 31)
    assert hass.states.get(HEARD_BY).state == "Office"


async def test_last_seen_throttled_while_present(hass: HomeAssistant, clock: Clock) -> None:
    add_proxy(hass, GARAGE_PROXY, "Garage")
    enable_entity(hass, "sensor", "last_seen", "car_tag_last_seen")
    await setup_tag(hass)
    inject(clock, ADVERT_HEX)
    await hass.async_block_till_done()
    first = hass.states.get(LAST_SEEN).state

    # Heard again a minute later: still present, so the value holds (fewer recorder rows).
    await tick(hass, clock, 60)
    inject(clock, ADVERT_HEX, address="4A:00:00:00:00:09")
    await hass.async_block_till_done()
    await tick(hass, clock, 31)
    assert hass.states.get(LAST_SEEN).state == first

    # After five minutes it moves on.
    for _ in range(10):
        await tick(hass, clock, 30)
        inject(clock, ADVERT_HEX, address=f"4A:00:00:00:01:{_:02d}")
        await hass.async_block_till_done()
    moved = hass.states.get(LAST_SEEN).state
    assert moved != first

    # Once away, it shows the exact time it was last heard, and then holds still.
    await tick(hass, clock, 620)
    assert hass.states.get(PRESENCE).state == STATE_OFF
    away_value = hass.states.get(LAST_SEEN).state
    assert dt_util.parse_datetime(away_value) >= dt_util.parse_datetime(moved)
    await tick(hass, clock, 300)
    assert hass.states.get(LAST_SEEN).state == away_value


async def test_no_deprecated_device_lookup(
    hass: HomeAssistant, clock: Clock, entry: MockConfigEntry, caplog: pytest.LogCaptureFixture
) -> None:
    inject(clock, ADVERT_HEX)
    await hass.async_block_till_done()
    assert hass.states.get(HEARD_BY).state == "Garage"
    assert "async_get_device" not in caplog.text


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
    """After a battery change the tag's clock reads 2020 until the phone sets it."""
    inject(clock, RESET_CLOCK_ADVERT_HEX)
    await hass.async_block_till_done()
    await tick(hass, clock, 31)
    assert hass.states.get(PRESENCE).state == STATE_OFF
    assert entry.runtime_data.unset_clock_adverts >= 1

    # Once the phone has set the clock, the tag is recognised again.
    inject(clock, ADVERT_HEX, address="5C:00:00:00:00:04")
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


async def test_invalid_stored_keys_give_a_translated_error(hass: HomeAssistant, clock: Clock) -> None:
    bad = MockConfigEntry(
        domain=DOMAIN,
        unique_id=DEVICE_ID,
        title="Car tag",
        data={"encryption_key": "AAEC", "privacy_id_seed": SEED, "privacy_id_iv": IV},
    )
    bad.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(bad.entry_id)
    assert bad.state is ConfigEntryState.SETUP_ERROR
    assert bad.error_reason_translation_key == "invalid_stored_keys"


async def test_changing_away_time_reloads(
    hass: HomeAssistant, clock: Clock, entry: MockConfigEntry
) -> None:
    result = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(result["flow_id"], {"away_after": 120})
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data.away_after == 120

    inject(clock, ADVERT_HEX)
    await hass.async_block_till_done()
    await tick(hass, clock, 150)
    assert hass.states.get(PRESENCE).state == STATE_OFF


async def test_tag_state_connected_with_raw_value(
    hass: HomeAssistant, clock: Clock, entry: MockConfigEntry
) -> None:
    inject(clock, STATE5_ADVERT_HEX)
    await hass.async_block_till_done()
    state = hass.states.get(TAG_STATE)
    assert state.state == "connected"
    assert state.attributes["raw_state"] == 5

    clock.now += 1
    inject(clock, STATE4_ADVERT_HEX, address="4A:00:00:00:00:44")
    await hass.async_block_till_done()
    state = hass.states.get(TAG_STATE)
    assert state.state == "connected"
    assert state.attributes["raw_state"] == 4
