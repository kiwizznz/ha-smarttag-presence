"""The add-a-tag screens."""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.smarttag_presence.const import (
    CONF_AWAY_AFTER,
    CONF_ENCRYPTION_KEY,
    CONF_PRIVACY_ID_SEED,
    DOMAIN,
)

from .conftest import DEVICE_ID, IV, KEY, SEED, device_json

pytestmark = pytest.mark.usefixtures("ha_ready")

KEYS2 = "AQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQE="


@pytest.fixture(autouse=True)
def no_setup():
    """Don't start the tracker in these tests."""
    with patch(
        "custom_components.smarttag_presence.async_setup_entry", return_value=True
    ) as mock:
        yield mock


async def _start(hass: HomeAssistant, option: str):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.MENU
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": option}
    )


async def test_paste_raw_json(hass: HomeAssistant) -> None:
    result = await _start(hass, "paste")
    assert result["step_id"] == "paste"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"raw_json": json.dumps(device_json())}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Car tag"
    assert result["result"].unique_id == DEVICE_ID
    assert result["data"][CONF_ENCRYPTION_KEY] == KEY
    assert result["data"][CONF_PRIVACY_ID_SEED] == SEED
    assert result["options"] == {CONF_AWAY_AFTER: 600}


@pytest.mark.parametrize(
    ("text", "error"),
    [
        ("{not json", "invalid_json"),
        (json.dumps({"deviceId": "x", "label": "Lamp"}), "no_keys"),
        (json.dumps(device_json(seed="AQID")), "invalid_json"),
    ],
)
async def test_paste_errors(hass: HomeAssistant, text: str, error: str) -> None:
    result = await _start(hass, "paste")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"raw_json": text}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}

    # It recovers once good JSON is pasted.
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"raw_json": json.dumps(device_json())}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_paste_already_configured(hass: HomeAssistant) -> None:
    MockConfigEntry(domain=DOMAIN, unique_id=DEVICE_ID).add_to_hass(hass)
    result = await _start(hass, "paste")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"raw_json": json.dumps(device_json())}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_manual(hass: HomeAssistant) -> None:
    result = await _start(hass, "manual")
    form = {
        "name": "Keys",
        "encryption_key": KEY,
        "privacy_id_seed": SEED,
        "privacy_id_iv": IV,
        "pool_size": 2000,
    }
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**form, "privacy_id_seed": "AQID"}
    )
    assert result["errors"] == {"base": "invalid_keys"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], form)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Keys"
    # No SmartThings device ID, so the unique ID is a key fingerprint (not the key itself).
    assert result["result"].unique_id not in (KEY, SEED, IV)
    assert len(result["result"].unique_id) == 16


async def test_paste_several_tags_then_pick(hass: HomeAssistant) -> None:
    pasted = {"items": [device_json("Car tag"), device_json("Keys", "keys-id", key=KEYS2),
                        {"deviceId": "lamp", "label": "Lamp"}]}
    result = await _start(hass, "paste")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"raw_json": json.dumps(pasted)}
    )
    assert result["step_id"] == "pick"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"tags": [DEVICE_ID, "keys-id"]}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    titles = sorted(e.title for e in hass.config_entries.async_entries(DOMAIN))
    assert titles == ["Car tag", "Keys"]


async def test_paste_skips_tags_already_added(hass: HomeAssistant) -> None:
    MockConfigEntry(domain=DOMAIN, unique_id=DEVICE_ID).add_to_hass(hass)
    pasted = [device_json("Car tag"), device_json("Keys", "keys-id", key=KEYS2)]
    result = await _start(hass, "paste")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"raw_json": json.dumps(pasted)}
    )
    # Only one new tag left, so it is added straight away.
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Keys"


async def test_menu_has_no_cloud_option(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["menu_options"] == ["paste", "manual"]


async def test_options(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(domain=DOMAIN, unique_id=DEVICE_ID, options={CONF_AWAY_AFTER: 600})
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_AWAY_AFTER: 300}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == {CONF_AWAY_AFTER: 300}


async def test_reconfigure_replaces_keys(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=DEVICE_ID,
        title="Car tag",
        data={"device_id": DEVICE_ID, CONF_ENCRYPTION_KEY: KEYS2, CONF_PRIVACY_ID_SEED: SEED,
              "privacy_id_iv": IV, "pool_size": 2000},
    )
    entry.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"raw_json": json.dumps(device_json())}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data[CONF_ENCRYPTION_KEY] == KEY


async def test_reconfigure_wrong_tag(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(domain=DOMAIN, unique_id=DEVICE_ID, title="Car tag",
                            data={CONF_ENCRYPTION_KEY: KEY})
    entry.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"raw_json": json.dumps(device_json("Keys", "keys-id"))}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_tag"


@pytest.mark.parametrize(
    ("text", "error"),
    [
        ("{not json", "invalid_json"),
        (json.dumps({"deviceId": "x", "label": "Lamp"}), "no_keys"),
        (json.dumps([device_json(), device_json("Keys", "keys-id", key=KEYS2)]), "one_tag_only"),
    ],
)
async def test_reconfigure_errors(hass: HomeAssistant, text: str, error: str) -> None:
    entry = MockConfigEntry(domain=DOMAIN, unique_id=DEVICE_ID, title="Car tag",
                            data={CONF_ENCRYPTION_KEY: KEY})
    entry.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"raw_json": text})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}
