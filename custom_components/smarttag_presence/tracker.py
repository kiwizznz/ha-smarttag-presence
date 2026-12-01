"""Follows one SmartTag through Home Assistant's Bluetooth stack."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from bluetooth_data_tools import monotonic_time_coarse
from homeassistant.components import bluetooth
from homeassistant.components.bluetooth import (
    BluetoothCallbackReplay,
    BluetoothChange,
    BluetoothScanningMode,
    BluetoothServiceInfoBleak,
)
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util

from .const import (
    LAST_SEEN_MIN_STEP,
    REFRESH_INTERVAL,
    SERVICE_DATA_UUID,
    STARTUP_GRACE,
)
from .tagcrypto import MAX_CLOCK_SKEW, TagAdvert, TagMatcher, parse_advert

_LOGGER = logging.getLogger(__name__)


def _wall_time() -> float:
    """Current Unix time, separate so tests can pin it."""
    return dt_util.utcnow().timestamp()


@dataclass(frozen=True)
class Place:
    """A scanner, and the area its device is in."""

    scanner: str
    area: str | None

    @property
    def name(self) -> str:
        """The area if the scanner has one, else the scanner's name."""
        return self.area or self.scanner


@dataclass
class Sighting:
    """The most recent advert heard from the tag."""

    advert: TagAdvert
    address: str
    rssi: int
    source: str
    monotonic: float
    wall: datetime
    place: Place


class TagTracker:
    """Matches 0xFD5A adverts against one tag's keys and keeps its latest state."""

    def __init__(
        self, hass: HomeAssistant, matcher: TagMatcher, away_after: int, name: str = "SmartTag"
    ) -> None:
        self.hass = hass
        self.away_after = away_after
        self.matcher = matcher
        self.name = name
        self._started = monotonic_time_coarse()
        self.sighting: Sighting | None = None
        # Where the tag is reported as heard. A change must hold for two refreshes in a row,
        # because a tag's new address is first owned by whichever scanner hears it first.
        self.place: Place | None = None
        self._pending_place: Place | None = None
        # "Last seen" as reported: at most every LAST_SEEN_MIN_STEP while present, exact on leaving.
        self.last_seen_reported: datetime | None = None
        self._was_present = False
        # Correctly signed adverts dropped because the tag's clock was too far from now.
        self.stale_adverts = 0
        # Of those, how many came from a tag whose clock was reset (new battery).
        self.unset_clock_adverts = 0
        self._listeners: list[CALLBACK_TYPE] = []
        self._unsubs: list[CALLBACK_TYPE] = []

    @callback
    def async_start(self) -> None:
        # No replay of cached adverts: the refresh below reads the same history in one pass.
        self._unsubs.append(
            bluetooth.async_register_callback(
                self.hass,
                self._async_on_advertisement,
                {"service_data_uuid": SERVICE_DATA_UUID, "connectable": False},
                BluetoothScanningMode.PASSIVE,
                replay=BluetoothCallbackReplay.DISABLED,
            )
        )
        self._unsubs.append(
            async_track_time_interval(
                self.hass, self._async_refresh, timedelta(seconds=REFRESH_INTERVAL)
            )
        )
        self._async_refresh()

    @callback
    def async_stop(self) -> None:
        while self._unsubs:
            self._unsubs.pop()()

    @callback
    def async_add_listener(self, update: CALLBACK_TYPE) -> Callable[[], None]:
        self._listeners.append(update)

        def remove() -> None:
            self._listeners.remove(update)

        return remove

    @property
    def in_startup_grace(self) -> bool:
        """True shortly after start-up, before the scanners have had time to report."""
        return (
            self.sighting is None
            and monotonic_time_coarse() - self._started < min(STARTUP_GRACE, self.away_after)
        )

    @property
    def present(self) -> bool:
        if self.sighting is None:
            return False
        return monotonic_time_coarse() - self.sighting.monotonic <= self.away_after

    @property
    def last_seen(self) -> datetime | None:
        """The exact time the tag was last heard."""
        return self.sighting.wall if self.sighting is not None else None

    def _advert_from(self, info: BluetoothServiceInfoBleak) -> TagAdvert | None:
        data = info.service_data.get(SERVICE_DATA_UUID)
        if data is None or (advert := parse_advert(data)) is None:
            return None
        if not self.matcher.signature_ok(advert):
            return None
        if not self.matcher.is_fresh(advert, _wall_time()):
            self.stale_adverts += 1
            if advert.clock_unset:
                self.unset_clock_adverts += 1
                if self.unset_clock_adverts == 1:
                    _LOGGER.warning(
                        "%s: the tag's clock was reset, probably by a new battery. It will be "
                        "recognised again once your phone has set it, usually within minutes "
                        "of the phone being nearby",
                        self.name,
                    )
            elif self.stale_adverts - self.unset_clock_adverts == 1:
                _LOGGER.warning(
                    "%s: ignoring a signed advert whose tag clock is more than %s hours from "
                    "now; check Home Assistant's clock, or this may be a replayed recording",
                    self.name,
                    MAX_CLOCK_SKEW // 3600,
                )
            return None
        return advert

    def _describe_source(self, source: str) -> Place:
        scanner = bluetooth.async_scanner_by_source(self.hass, source)
        area_name = None
        devices = dr.async_get(self.hass).async_get_devices(
            connections={(dr.CONNECTION_BLUETOOTH, source)}
        )
        if (area_id := next((d.area_id for d in devices if d.area_id), None)) and (
            area := ar.async_get(self.hass).async_get_area(area_id)
        ):
            area_name = area.name
        return Place(scanner.name if scanner else source, area_name)

    @callback
    def _record(self, info: BluetoothServiceInfoBleak, advert: TagAdvert) -> None:
        current = self.sighting
        if current is not None and info.time < current.monotonic:
            return
        if current is not None and current.source == info.source:
            place = current.place
        else:
            place = self._describe_source(info.source)
        age = max(monotonic_time_coarse() - info.time, 0)
        wall = dt_util.utc_from_timestamp(int(_wall_time() - age))
        self.sighting = Sighting(
            advert, info.address, info.rssi, info.source, info.time, wall, place
        )

    @callback
    def _async_on_advertisement(
        self, info: BluetoothServiceInfoBleak, change: BluetoothChange
    ) -> None:
        if (advert := self._advert_from(info)) is None:
            return
        self._record(info, advert)
        self._update_derived(settle_place=False)
        self._async_notify()

    @callback
    def _async_refresh(self, _now: datetime | None = None) -> None:
        """Pick up the freshest matching advert from HA's history and notify entities."""
        for info in bluetooth.async_discovered_service_info(self.hass, connectable=False):
            if (advert := self._advert_from(info)) is not None:
                self._record(info, advert)
        self._update_derived(settle_place=True)
        self._async_notify()

    @callback
    def _update_derived(self, settle_place: bool) -> None:
        """Update the debounced place and the reported last-seen time."""
        present = self.present
        if present != self._was_present:
            self._was_present = present
            if present and self.sighting is not None:
                _LOGGER.debug("%s: present, heard by %s", self.name, self.sighting.place.name)
            else:
                _LOGGER.debug("%s: away, not heard for %s s", self.name, self.away_after)

        if self.sighting is not None:
            candidate = self.sighting.place
            if self.place is None:
                self.place = candidate
            elif candidate == self.place:
                self._pending_place = None
            elif settle_place:
                if candidate == self._pending_place:
                    self.place, self._pending_place = candidate, None
                else:
                    self._pending_place = candidate

        seen = self.last_seen
        reported = self.last_seen_reported
        if seen is not None and (
            reported is None
            or not present
            or seen - reported >= timedelta(seconds=LAST_SEEN_MIN_STEP)
        ):
            self.last_seen_reported = seen

    @callback
    def _async_notify(self) -> None:
        for update in list(self._listeners):
            update()
