"""Follows one SmartTag through Home Assistant's Bluetooth stack."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from bluetooth_data_tools import monotonic_time_coarse
from homeassistant.components import bluetooth
from homeassistant.components.bluetooth import (
    BluetoothChange,
    BluetoothScanningMode,
    BluetoothServiceInfoBleak,
)
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util

from .const import REFRESH_INTERVAL, SERVICE_DATA_UUID, STARTUP_GRACE
from .tagcrypto import (
    MAX_CLOCK_SKEW,
    REPLAY_WINDOW_INTERVALS,
    TagAdvert,
    TagMatcher,
    parse_advert,
)

_LOGGER = logging.getLogger(__name__)


def _wall_time() -> float:
    """Current Unix time, separate so tests can pin it."""
    return dt_util.utcnow().timestamp()


@dataclass
class Sighting:
    """The most recent advert heard from the tag."""

    advert: TagAdvert
    address: str
    rssi: int
    source: str
    monotonic: float
    scanner: str
    area: str | None

    @property
    def place(self) -> str:
        """Where the tag was heard: the scanner's area if it has one, else the scanner name."""
        return self.area or self.scanner


class TagTracker:
    """Matches 0xFD5A adverts against one tag's keys and keeps its latest state."""

    def __init__(self, hass: HomeAssistant, matcher: TagMatcher, away_after: int) -> None:
        self.hass = hass
        self.away_after = away_after
        self.matcher = matcher
        self._started = monotonic_time_coarse()
        self.sighting: Sighting | None = None
        # Correctly signed adverts dropped because the tag's clock was too far from now, or ran
        # backwards while unset.
        self.stale_adverts = 0
        # Newest counter seen while the tag's clock is unset (after a battery change).
        self._unset_clock_high: int | None = None
        self._listeners: list[CALLBACK_TYPE] = []
        self._unsubs: list[CALLBACK_TYPE] = []

    @callback
    def async_start(self) -> None:
        self._unsubs.append(
            bluetooth.async_register_callback(
                self.hass,
                self._async_on_advertisement,
                {"service_data_uuid": SERVICE_DATA_UUID, "connectable": False},
                BluetoothScanningMode.PASSIVE,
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
        if self.sighting is None:
            return None
        age = monotonic_time_coarse() - self.sighting.monotonic
        return dt_util.utcnow() - timedelta(seconds=max(age, 0))

    def _advert_from(self, info: BluetoothServiceInfoBleak) -> TagAdvert | None:
        data = info.service_data.get(SERVICE_DATA_UUID)
        if data is None or (advert := parse_advert(data)) is None:
            return None
        if not self.matcher.signature_ok(advert):
            return None
        if not self.matcher.is_fresh(advert, _wall_time()):
            self.stale_adverts += 1
            if self.stale_adverts == 1:
                _LOGGER.warning(
                    "Ignoring a signed advert whose tag clock is more than %s hours from now; "
                    "check Home Assistant's clock, or this may be a replayed recording",
                    MAX_CLOCK_SKEW // 3600,
                )
            return None
        if advert.clock_unset:
            # No real time to compare with, so compare with the newest advert seen from this tag.
            high = self._unset_clock_high
            if high is not None and advert.aging_counter < high - REPLAY_WINDOW_INTERVALS:
                self.stale_adverts += 1
                return None
            self._unset_clock_high = max(high or 0, advert.aging_counter)
        return advert

    def _describe_source(self, source: str) -> tuple[str, str | None]:
        scanner = bluetooth.async_scanner_by_source(self.hass, source)
        name = scanner.name if scanner else source
        area_name = None
        device = dr.async_get(self.hass).async_get_device(
            connections={(dr.CONNECTION_BLUETOOTH, source)}
        )
        if device and device.area_id and (area := ar.async_get(self.hass).async_get_area(device.area_id)):
            area_name = area.name
        return name, area_name

    @callback
    def _record(self, info: BluetoothServiceInfoBleak, advert: TagAdvert) -> None:
        current = self.sighting
        if current is not None and info.time < current.monotonic:
            return
        if current is not None and current.source == info.source:
            scanner, area = current.scanner, current.area
        else:
            scanner, area = self._describe_source(info.source)
        self.sighting = Sighting(
            advert=advert,
            address=info.address,
            rssi=info.rssi,
            source=info.source,
            monotonic=info.time,
            scanner=scanner,
            area=area,
        )

    @callback
    def _async_on_advertisement(
        self, info: BluetoothServiceInfoBleak, change: BluetoothChange
    ) -> None:
        if (advert := self._advert_from(info)) is None:
            return
        self._record(info, advert)
        self._async_notify()

    @callback
    def _async_refresh(self, _now: datetime | None = None) -> None:
        """Pick up the freshest matching advert from HA's history and notify entities."""
        for info in bluetooth.async_discovered_service_info(self.hass, connectable=False):
            if (advert := self._advert_from(info)) is not None:
                self._record(info, advert)
        self._async_notify()

    @callback
    def _async_notify(self) -> None:
        for update in list(self._listeners):
            update()
