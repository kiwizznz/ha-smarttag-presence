"""Shared fixtures and synthetic tag keys (not a real tag)."""

from __future__ import annotations

from unittest.mock import PropertyMock, patch

import pytest

# Made-up key material. The expected values in test_tagcrypto.py were computed separately
# with the openssl command line tool from these same inputs.
KEY = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8="
SEED = "AQIDBAUGBwg="
IV = "oKGio6SlpqeoqaqrrK2urw=="
DEVICE_ID = "11111111-2222-3333-4444-555555555555"

# A valid advert for these keys: state 0x12, aging counter 0x036ecc, pool entry 1, byte 12 0xc5.
ADVERT_HEX = "12cc6e036d78f23f7b7fa80bc5000000dc0ce7e1"
# Pool entry 2, state 0x11, counter 0x036ecd, byte 12 0xc6, signature computed with openssl.
OTHER_POOL_ADVERT_HEX = "11cd6e0308933391e8f36ea6c60000003b4496b6"
# A signed advert from a tag whose clock restarted after a battery change (counter 0x000123),
# computed with openssl.
RESET_CLOCK_ADVERT_HEX = "15230100b1901ed685b7f167c700000077317031"
# The ADVERT_HEX advert with tag state 4 and with tag state 5 (both "connected"), signed with openssl.
STATE4_ADVERT_HEX = "14cc6e036d78f23f7b7fa80bc5000000b95c112c"
STATE5_ADVERT_HEX = "15cc6e036d78f23f7b7fa80bc5000000be5dfb60"
# Unix time inside the 15-minute interval of counter 0x036ecc (1 Dec 2026, 11:07:30 UTC).
ADVERT_TIME = 1593648000 + 0x036ECC * 900 + 450


def device_json(
    label: str = "Car tag", device_id: str = DEVICE_ID, key: str = KEY, seed: str = SEED
) -> dict:
    """A SmartThings device object shaped like the Raw JSON in SmartThings Advanced."""
    return {
        "deviceId": device_id,
        "name": "Tag2(UWB)",
        "label": label,
        "deviceModel": "IM-SmartTag2-BLE-UWB",
        "type": "BLE_D2D",
        "bleD2D": {
            "encryptionKey": key,
            "cipher": "AES_128-CBC-PKCS7Padding",
            "bleDeviceType": "TAG",
            "metadata": {
                "privacyIdPoolSize": 2000,
                "privacyIdSeed": seed,
                "privacyIdInitialVector": IV,
            },
        },
        "components": [{"id": "main", "capabilities": [{"id": "alarm", "version": 1}]}],
    }


@pytest.fixture(autouse=True, scope="session")
def no_bluez_history():
    """The harness fakes a Linux adapter; without BlueZ on D-Bus (macOS, CI) its history lookup fails."""
    with patch(
        "bluetooth_adapters.systems.linux.LinuxAdapters.history",
        new_callable=PropertyMock,
        return_value={},
    ):
        yield


@pytest.fixture
def ha_ready(enable_custom_integrations, enable_bluetooth):
    """Load custom_components, with the test harness's mocked Bluetooth adapters."""
    return
