"""Samsung SmartTag offline-finding advert matching.

Sources:
- Yu, Henderson, Tiu, Haines, "Privacy Analysis of Samsung's Crowd-Sourced Bluetooth Location
  Tracking System", USENIX Security 2024, sections 3.1 and 3.3.
- uTag wiki, https://github.com/KieronQuinn/uTag/wiki/BLE-Privacy-ID

The tag broadcasts 20 bytes of service data under UUID 0xFD5A:

    0      state byte (high nibble version, bit 3 advert type, low 3 bits tag state)
    1-3    aging counter, little endian, (unix time - 1593648000) / 900
    4-11   privacy ID, drawn from a pool derived from the tag's keys
    12     high nibble region, bit 3 E2E encryption, bit 2 UWB, bits 0-1 battery level
    13-15  reserved
    16-19  signature

This module has no Home Assistant imports so it can be tested on its own.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from typing import Any

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

ADVERT_LENGTH = 20
AGING_EPOCH = 1593648000
AGING_INTERVAL = 900
DEFAULT_POOL_SIZE = 2000
# How far a tag's own clock (the aging counter) may be from now. Tags drift by minutes; this stops
# a recorded advert from being replayed hours later.
MAX_CLOCK_SKEW = 2 * 3600
# A new battery restarts a tag's clock from zero until the owner's phone sets it again (within
# minutes when the phone is nearby). Genuine clocks are years past 1 Jan 2024, so any earlier
# counter means the clock is unset. Such adverts are rejected: with no real time to check
# against, a recording made then could be replayed at any later time.
UNSET_CLOCK_LIMIT = (1704067200 - AGING_EPOCH) // AGING_INTERVAL

BATTERY_LEVELS = ("very_low", "low", "medium", "full")
# States 4 and 5 are both "connected to one device". Sources disagree on what separates them, and
# tags held connected by their owner's own phone have been seen reporting either, so they share a
# name; the raw value is kept as an attribute.
TAG_STATES = {
    1: "premature_lost",
    2: "lost",
    3: "overmature_lost",
    4: "connected",
    5: "connected",
    6: "connected_two",
}


class InvalidTagKeys(ValueError):
    """The tag values could not be decoded."""


def _b64decode(value: str) -> bytes:
    """Decode standard or URL-safe base64, with or without padding."""
    text = "".join(str(value).split())
    text = text.replace("-", "+").replace("_", "/")
    text += "=" * (-len(text) % 4)
    try:
        return base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError) as err:
        raise InvalidTagKeys(f"not valid base64: {err}") from err


def _aes_cbc_pkcs7(key: bytes, iv: bytes, data: bytes) -> bytes:
    padder = padding.PKCS7(128).padder()
    padded = padder.update(data) + padder.finalize()
    encryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    return encryptor.update(padded) + encryptor.finalize()


def _kdf(secret: bytes, label: bytes) -> bytes:
    return hashlib.sha256(secret + (1).to_bytes(4, "big") + label).digest()[:16]


@dataclass(frozen=True)
class TagKeys:
    """Key material for one tag, taken from its SmartThings `bleD2D` record."""

    encryption_key: bytes
    privacy_id_seed: bytes
    privacy_id_iv: bytes
    pool_size: int = DEFAULT_POOL_SIZE

    @classmethod
    def from_strings(
        cls,
        encryption_key: str,
        privacy_id_seed: str,
        privacy_id_iv: str,
        pool_size: int | str | None = None,
    ) -> TagKeys:
        """Build keys from the base64 strings SmartThings shows, checking their lengths."""
        key = _b64decode(encryption_key)
        seed = _b64decode(privacy_id_seed)
        iv = _b64decode(privacy_id_iv)
        if len(key) < 16:
            raise InvalidTagKeys("encryptionKey must decode to at least 16 bytes")
        if len(seed) != 8:
            raise InvalidTagKeys("privacyIdSeed must decode to 8 bytes")
        if len(iv) != 16:
            raise InvalidTagKeys("privacyIdInitialVector must decode to 16 bytes")
        try:
            size = int(pool_size) if pool_size not in (None, "") else DEFAULT_POOL_SIZE
        except (TypeError, ValueError) as err:
            raise InvalidTagKeys("pool size must be a whole number") from err
        if not 1 <= size <= 65535:
            raise InvalidTagKeys("pool size must be between 1 and 65535")
        return cls(key, seed, iv, size)

    @property
    def fingerprint(self) -> str:
        """A short, non-secret identifier for these keys."""
        return hashlib.sha256(self.encryption_key + self.privacy_id_seed).hexdigest()[:16]


def derive_subkeys(keys: TagKeys) -> tuple[bytes, bytes]:
    """Return (privacy ID key, advert signing key)."""
    master = keys.encryption_key[:16]
    return _kdf(master, b"privacy"), _kdf(master, b"signing")


def privacy_id_pool(keys: TagKeys) -> frozenset[bytes]:
    """All privacy IDs the tag can broadcast.

    The paper counts i from 1 to the pool size and uTag from 0 to size - 1, so both ends are
    included.
    """
    pid_key, _ = derive_subkeys(keys)
    pool = set()
    for i in range(keys.pool_size + 1):
        hi, lo = (i >> 8) & 0xFF, i & 0xFF
        block = bytes((hi, lo)) + keys.privacy_id_seed + bytes((hi, lo))
        pool.add(_aes_cbc_pkcs7(pid_key, keys.privacy_id_iv, block)[:8])
    return frozenset(pool)


@dataclass(frozen=True)
class TagAdvert:
    """The fields of one 0xFD5A advert."""

    raw: bytes
    version: int
    advert_type: int
    state: int
    aging_counter: int
    privacy_id: bytes
    region: int
    e2e_encryption: bool
    uwb: bool
    battery: int
    signature: bytes

    @property
    def battery_level(self) -> str:
        return BATTERY_LEVELS[self.battery]

    @property
    def state_name(self) -> str:
        return TAG_STATES.get(self.state, "unknown")

    @property
    def clock_unset(self) -> bool:
        """True when the tag's clock restarted from zero (new battery) and hasn't been set yet."""
        return self.aging_counter < UNSET_CLOCK_LIMIT

    @property
    def aging_time(self) -> int:
        """The tag's own clock, as a Unix timestamp (15-minute resolution)."""
        return AGING_EPOCH + self.aging_counter * AGING_INTERVAL


def parse_advert(data: bytes) -> TagAdvert | None:
    """Split a 0xFD5A payload into its fields, or return None if it is not a tag advert."""
    if len(data) != ADVERT_LENGTH:
        return None
    first, flags = data[0], data[12]
    return TagAdvert(
        raw=bytes(data),
        version=first >> 4,
        advert_type=(first >> 3) & 0x01,
        state=first & 0x07,
        aging_counter=int.from_bytes(data[1:4], "little"),
        privacy_id=bytes(data[4:12]),
        region=flags >> 4,
        e2e_encryption=bool(flags & 0x08),
        uwb=bool(flags & 0x04),
        battery=flags & 0x03,
        signature=bytes(data[16:20]),
    )


class TagMatcher:
    """Decides whether an advert came from one particular tag."""

    def __init__(self, keys: TagKeys) -> None:
        self._iv = keys.privacy_id_iv
        self._pool = privacy_id_pool(keys)
        _, self._signing_key = derive_subkeys(keys)

    def in_pool(self, advert: TagAdvert) -> bool:
        """Whether the privacy ID is one this tag's current pool can produce (for diagnostics)."""
        return advert.privacy_id in self._pool

    def signature_ok(self, advert: TagAdvert) -> bool:
        expected = _aes_cbc_pkcs7(self._signing_key, self._iv, advert.raw[:16])[:4]
        return hmac.compare_digest(expected, advert.signature)

    @staticmethod
    def is_fresh(advert: TagAdvert, now: float) -> bool:
        """Whether the tag's clock is within MAX_CLOCK_SKEW of `now` (Unix time).

        An unset clock (new battery, not yet set by the owner's phone) is never fresh.
        """
        middle_of_interval = advert.aging_time + AGING_INTERVAL / 2
        return abs(middle_of_interval - now) <= MAX_CLOCK_SKEW

    def matches(self, advert: TagAdvert, now: float | None = None) -> bool:
        """True for an advert signed with this tag's key whose clock is current.

        The signature covers bytes 0-15, including the aging counter, so a recorded advert can't be
        re-dated, and the clock check makes recordings useless after MAX_CLOCK_SKEW. A live relay
        of the tag's broadcast can't be detected over Bluetooth. The pool isn't needed for
        matching: the signature uses only the key and IV, so it also survives a reissued pool.
        """
        return self.signature_ok(advert) and self.is_fresh(
            advert, time.time() if now is None else now
        )


@dataclass(frozen=True)
class TagRecord:
    """A tag as described by SmartThings."""

    name: str
    device_id: str | None
    encryption_key: str
    privacy_id_seed: str
    privacy_id_iv: str
    pool_size: int


def _pool_size_from(metadata: dict[str, Any]) -> int:
    size = metadata.get("privacyIdPoolSize")
    if size is None:
        size = (metadata.get("pidPoolSize") or {}).get("currentPidPoolSize")
    try:
        return int(size) if size is not None else DEFAULT_POOL_SIZE
    except (TypeError, ValueError):
        return DEFAULT_POOL_SIZE


def tag_record_from_device(device: dict[str, Any]) -> TagRecord | None:
    """Pull the tag keys out of a SmartThings device object (or a bare bleD2D object).

    Returns None when the object holds no tag keys.
    """
    if not isinstance(device, dict):
        return None
    ble = device.get("bleD2D") if "bleD2D" in device else device
    if not isinstance(ble, dict):
        return None
    metadata = ble.get("metadata") or {}
    key = ble.get("encryptionKey")
    seed = metadata.get("privacyIdSeed")
    iv = metadata.get("privacyIdInitialVector")
    if not (key and seed and iv):
        return None
    name = device.get("label") or device.get("name") or "SmartTag"
    return TagRecord(
        name=str(name),
        device_id=device.get("deviceId"),
        encryption_key=str(key),
        privacy_id_seed=str(seed),
        privacy_id_iv=str(iv),
        pool_size=_pool_size_from(metadata),
    )


def tag_records_from_json(text: str) -> list[TagRecord]:
    """Parse pasted JSON: one device, a list of devices, or a SmartThings `items` page."""
    try:
        data = json.loads(text)
    except (TypeError, ValueError) as err:
        # Selecting all of the Raw JSON window can also pick up its title and buttons.
        start, end = str(text).find("{"), str(text).rfind("}")
        try:
            data = json.loads(str(text)[start : end + 1]) if 0 <= start < end else None
        except ValueError:
            data = None
        if data is None:
            raise InvalidTagKeys(f"not valid JSON: {err}") from err
    if isinstance(data, dict) and isinstance(data.get("items"), list):
        candidates = data["items"]
    elif isinstance(data, list):
        candidates = data
    else:
        candidates = [data]
    return [record for item in candidates if (record := tag_record_from_device(item))]
