"""Key derivation and advert parsing, checked against values computed with openssl."""

from __future__ import annotations

import json

import pytest

from custom_components.smarttag_presence.tagcrypto import (
    MAX_CLOCK_SKEW,
    InvalidTagKeys,
    TagKeys,
    TagMatcher,
    derive_subkeys,
    parse_advert,
    privacy_id_pool,
    tag_records_from_json,
)

from .conftest import (
    ADVERT_HEX,
    ADVERT_TIME,
    IV,
    KEY,
    OTHER_POOL_ADVERT_HEX,
    RESET_CLOCK_ADVERT_HEX,
    SEED,
    STATE4_ADVERT_HEX,
    STATE5_ADVERT_HEX,
    device_json,
)


@pytest.fixture
def keys() -> TagKeys:
    return TagKeys.from_strings(KEY, SEED, IV, 2000)


def test_subkeys_match_openssl(keys: TagKeys) -> None:
    pid_key, signing_key = derive_subkeys(keys)
    assert pid_key.hex() == "88c169c374c51a6ffea6c2d013699645"
    assert signing_key.hex() == "0706d0ab7413ef706cb6e43989fc4133"


@pytest.mark.parametrize(
    "expected",
    [
        "b1901ed685b7f167",  # i = 0
        "6d78f23f7b7fa80b",  # i = 1
        "08933391e8f36ea6",  # i = 2
        "600d271238d7b039",  # i = 258, checks the high byte
        "c23fb61291db95c3",  # i = 2000, the paper's last index
    ],
)
def test_pool_matches_openssl(keys: TagKeys, expected: str) -> None:
    assert bytes.fromhex(expected) in privacy_id_pool(keys)


def test_pool_size(keys: TagKeys) -> None:
    assert len(privacy_id_pool(keys)) == 2001


def test_parse_advert() -> None:
    advert = parse_advert(bytes.fromhex(ADVERT_HEX))
    assert advert is not None
    assert advert.version == 1
    assert advert.state == 2
    assert advert.state_name == "lost"
    assert advert.aging_counter == 0x036ECC
    assert advert.aging_time == 1593648000 + 0x036ECC * 900
    assert advert.privacy_id.hex() == "6d78f23f7b7fa80b"
    assert advert.region == 12
    assert advert.uwb is True
    assert advert.e2e_encryption is False
    assert advert.battery_level == "low"


def test_parse_rejects_wrong_length() -> None:
    assert parse_advert(bytes(19)) is None
    assert parse_advert(bytes(21)) is None


def test_matcher(keys: TagKeys) -> None:
    matcher = TagMatcher(keys)
    good = parse_advert(bytes.fromhex(ADVERT_HEX))
    assert matcher.signature_ok(good)
    assert matcher.in_pool(good)
    assert matcher.matches(good, ADVERT_TIME)
    assert matcher.matches(parse_advert(bytes.fromhex(OTHER_POOL_ADVERT_HEX)), ADVERT_TIME)

    # A valid ID from the pool is not enough: the signature must check out.
    bad_sig = parse_advert(bytes.fromhex(ADVERT_HEX[:32] + "00000000"))
    assert matcher.in_pool(bad_sig)
    assert not matcher.matches(bad_sig, ADVERT_TIME)

    # Someone else's tag.
    stranger = parse_advert(bytes.fromhex("12cc6e030102030405060708c500000000000000"))
    assert not matcher.matches(stranger, ADVERT_TIME)


def test_tampered_advert_rejected(keys: TagKeys) -> None:
    """The signature covers the clock and flags, so a recording can't be re-dated or edited."""
    matcher = TagMatcher(keys)
    raw = bytearray(bytes.fromhex(ADVERT_HEX))
    raw[1] += 4  # move the aging counter on an hour
    assert not matcher.signature_ok(parse_advert(bytes(raw)))
    raw = bytearray(bytes.fromhex(ADVERT_HEX))
    raw[12] ^= 0x03  # change the battery bits
    assert not matcher.signature_ok(parse_advert(bytes(raw)))


@pytest.mark.parametrize(
    ("offset", "expected"),
    [
        (0, True),
        (MAX_CLOCK_SKEW - 900, True),  # a tag clock that has drifted is still accepted
        (-(MAX_CLOCK_SKEW - 900), True),
        (MAX_CLOCK_SKEW + 900, False),  # a recording replayed hours later
        (-(MAX_CLOCK_SKEW + 900), False),
    ],
)
def test_clock_must_be_current(keys: TagKeys, offset: int, expected: bool) -> None:
    advert = parse_advert(bytes.fromhex(ADVERT_HEX))
    assert TagMatcher(keys).matches(advert, ADVERT_TIME + offset) is expected


def test_reset_clock_after_battery_change(keys: TagKeys) -> None:
    advert = parse_advert(bytes.fromhex(RESET_CLOCK_ADVERT_HEX))
    assert advert.clock_unset
    assert advert.aging_counter == 0x000123
    assert not parse_advert(bytes.fromhex(ADVERT_HEX)).clock_unset
    # Correctly signed, but with no real time to check it could be a recording: rejected.
    assert TagMatcher(keys).signature_ok(advert)
    assert not TagMatcher(keys).matches(advert, ADVERT_TIME)


def test_signature_alone_matches_when_pool_changes() -> None:
    # Different seed (a reissued pool) but the same key and IV: the signature still proves it.
    other_pool = TagKeys.from_strings(KEY, "CAcGBQQDAgE=", IV, 2000)
    advert = parse_advert(bytes.fromhex(ADVERT_HEX))
    matcher = TagMatcher(other_pool)
    assert not matcher.in_pool(advert)
    assert matcher.matches(advert, ADVERT_TIME)


def test_url_safe_and_unpadded_base64() -> None:
    keys = TagKeys.from_strings(KEY.replace("+", "-").rstrip("="), SEED.rstrip("="), IV, None)
    assert keys.pool_size == 2000
    assert keys.encryption_key == bytes(range(32))


@pytest.mark.parametrize(
    ("key", "seed", "iv"),
    [
        ("not base64!", SEED, IV),
        ("AAEC", SEED, IV),  # too short
        (KEY, "AQID", IV),  # seed not 8 bytes
        (KEY, SEED, "AQID"),  # IV not 16 bytes
    ],
)
def test_invalid_keys(key: str, seed: str, iv: str) -> None:
    with pytest.raises(InvalidTagKeys):
        TagKeys.from_strings(key, seed, iv)


def test_records_from_single_device() -> None:
    records = tag_records_from_json(json.dumps(device_json()))
    assert len(records) == 1
    assert records[0].name == "Car tag"
    assert records[0].pool_size == 2000


def test_records_from_device_list_page() -> None:
    page = {"items": [device_json(), {"deviceId": "x", "label": "Lamp"}, device_json("Keys", "k")]}
    assert [r.name for r in tag_records_from_json(json.dumps(page))] == ["Car tag", "Keys"]


def test_records_from_bare_bled2d() -> None:
    records = tag_records_from_json(json.dumps(device_json()["bleD2D"]))
    assert records[0].device_id is None


def test_records_with_text_around_the_json() -> None:
    pasted = "Car tag\n" + json.dumps(device_json(), indent=2) + "\nClose"
    assert [r.name for r in tag_records_from_json(pasted)] == ["Car tag"]


def test_records_bad_json() -> None:
    with pytest.raises(InvalidTagKeys):
        tag_records_from_json("{not json")


@pytest.mark.parametrize("pool_size", ["many", 0, 70000])
def test_invalid_pool_size(pool_size: object) -> None:
    with pytest.raises(InvalidTagKeys):
        TagKeys.from_strings(KEY, SEED, IV, pool_size)  # type: ignore[arg-type]


def test_pool_size_from_other_fields() -> None:
    device = device_json()
    del device["bleD2D"]["metadata"]["privacyIdPoolSize"]
    device["bleD2D"]["metadata"]["pidPoolSize"] = {"currentPidPoolSize": 1500}
    assert tag_records_from_json(json.dumps(device))[0].pool_size == 1500
    device["bleD2D"]["metadata"]["pidPoolSize"] = {"currentPidPoolSize": "lots"}
    assert tag_records_from_json(json.dumps(device))[0].pool_size == 2000


def test_records_ignore_odd_shapes() -> None:
    odd = [["not", "a", "device"], {"label": "x", "bleD2D": "not an object"}, device_json()]
    assert [r.name for r in tag_records_from_json(json.dumps(odd))] == ["Car tag"]


def test_records_text_with_braces_but_no_json() -> None:
    with pytest.raises(InvalidTagKeys):
        tag_records_from_json("Raw JSON {this is not json} Close")


@pytest.mark.parametrize(("payload", "raw"), [(STATE4_ADVERT_HEX, 4), (STATE5_ADVERT_HEX, 5)])
def test_states_4_and_5_are_both_connected(keys: TagKeys, payload: str, raw: int) -> None:
    advert = parse_advert(bytes.fromhex(payload))
    assert advert.state == raw
    assert advert.state_name == "connected"
    assert TagMatcher(keys).matches(advert, ADVERT_TIME)
