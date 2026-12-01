"""Add SmartTags from the Home Assistant UI."""

from __future__ import annotations

from typing import Any

import probatio
from homeassistant.config_entries import (
    SOURCE_IMPORT,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_NAME
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
    TextSelectorConfig,
)

from . import SmartTagConfigEntry
from .const import (
    CONF_AWAY_AFTER,
    CONF_DEVICE_ID,
    CONF_ENCRYPTION_KEY,
    CONF_POOL_SIZE,
    CONF_PRIVACY_ID_IV,
    CONF_PRIVACY_ID_SEED,
    CONF_RAW_JSON,
    CONF_TAGS,
    DEFAULT_AWAY_AFTER,
    DOMAIN,
    MAX_AWAY_AFTER,
    MIN_AWAY_AFTER,
    PORTAL_URL,
)
from .tagcrypto import (
    DEFAULT_POOL_SIZE,
    InvalidTagKeys,
    TagKeys,
    TagRecord,
    tag_records_from_json,
)

PASTE_SCHEMA = probatio.Schema(
    {probatio.Required(CONF_RAW_JSON): TextSelector(TextSelectorConfig(multiline=True))}
)
MANUAL_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_NAME): str,
        probatio.Required(CONF_ENCRYPTION_KEY): str,
        probatio.Required(CONF_PRIVACY_ID_SEED): str,
        probatio.Required(CONF_PRIVACY_ID_IV): str,
        probatio.Optional(CONF_POOL_SIZE, default=DEFAULT_POOL_SIZE): probatio.All(
            probatio.Coerce(int), probatio.Range(min=1, max=65535)
        ),
    }
)



def _unique_id(record: TagRecord) -> str:
    if record.device_id:
        return record.device_id
    return TagKeys.from_strings(
        record.encryption_key, record.privacy_id_seed, record.privacy_id_iv, record.pool_size
    ).fingerprint


def _entry_data(record: TagRecord) -> dict[str, Any]:
    return {
        CONF_DEVICE_ID: record.device_id,
        CONF_ENCRYPTION_KEY: record.encryption_key,
        CONF_PRIVACY_ID_SEED: record.privacy_id_seed,
        CONF_PRIVACY_ID_IV: record.privacy_id_iv,
        CONF_POOL_SIZE: record.pool_size,
    }


def _record_from_data(name: str, data: dict[str, Any]) -> TagRecord:
    return TagRecord(
        name=name,
        device_id=data.get(CONF_DEVICE_ID),
        encryption_key=data[CONF_ENCRYPTION_KEY],
        privacy_id_seed=data[CONF_PRIVACY_ID_SEED],
        privacy_id_iv=data[CONF_PRIVACY_ID_IV],
        pool_size=int(data.get(CONF_POOL_SIZE) or DEFAULT_POOL_SIZE),
    )


def _validate(record: TagRecord) -> None:
    TagKeys.from_strings(
        record.encryption_key, record.privacy_id_seed, record.privacy_id_iv, record.pool_size
    )


class SmartTagConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add one SmartTag per config entry."""

    VERSION = 1

    def __init__(self) -> None:
        self._records: dict[str, TagRecord] = {}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: SmartTagConfigEntry) -> OptionsFlow:
        return SmartTagOptionsFlow()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(
            step_id="user",
            menu_options=["paste", "manual"],
            description_placeholders={"portal_url": PORTAL_URL},
        )

    async def async_step_paste(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Paste the Raw JSON shown by SmartThings Advanced."""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                records = tag_records_from_json(user_input[CONF_RAW_JSON])
                for record in records:
                    _validate(record)
            except InvalidTagKeys:
                errors["base"] = "invalid_json"
            else:
                if not records:
                    errors["base"] = "no_keys"
                else:
                    return await self._async_offer(records)
        return self.async_show_form(
            step_id="paste",
            data_schema=PASTE_SCHEMA,
            errors=errors,
            description_placeholders={"portal_url": PORTAL_URL},
        )

    async def async_step_manual(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Type in the three values by hand."""
        errors: dict[str, str] = {}
        if user_input is not None:
            record = TagRecord(
                name=user_input[CONF_NAME].strip() or "SmartTag",
                device_id=None,
                encryption_key=user_input[CONF_ENCRYPTION_KEY].strip(),
                privacy_id_seed=user_input[CONF_PRIVACY_ID_SEED].strip(),
                privacy_id_iv=user_input[CONF_PRIVACY_ID_IV].strip(),
                pool_size=user_input[CONF_POOL_SIZE],
            )
            try:
                _validate(record)
            except InvalidTagKeys:
                errors["base"] = "invalid_keys"
            else:
                return await self._async_create(record)
        return self.async_show_form(
            step_id="manual",
            data_schema=self.add_suggested_values_to_schema(MANUAL_SCHEMA, user_input),
            errors=errors,
            description_placeholders={"portal_url": PORTAL_URL},
        )

    async def async_step_pick(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Choose which of several tags to add."""
        if user_input is not None:
            chosen = [self._records[uid] for uid in user_input[CONF_TAGS] if uid in self._records]
            if chosen:
                for record in chosen[1:]:
                    self.hass.async_create_task(
                        self.hass.config_entries.flow.async_init(
                            DOMAIN,
                            context={"source": SOURCE_IMPORT},
                            data={CONF_NAME: record.name, **_entry_data(record)},
                        )
                    )
                return await self._async_create(chosen[0])
        options = [
            SelectOptionDict(value=uid, label=record.name) for uid, record in self._records.items()
        ]
        return self.async_show_form(
            step_id="pick",
            data_schema=probatio.Schema(
                {
                    probatio.Required(CONF_TAGS, default=list(self._records)): SelectSelector(
                        SelectSelectorConfig(options=options, multiple=True)
                    )
                }
            ),
        )

    async def async_step_import(self, import_data: dict[str, Any]) -> ConfigFlowResult:
        """Create the extra entries chosen in the pick step."""
        return await self._async_create(_record_from_data(import_data[CONF_NAME], import_data))

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Replace a tag's keys, for example after it was reset and added to SmartThings again."""
        errors: dict[str, str] = {}
        entry = self._get_reconfigure_entry()
        if user_input is not None:
            try:
                records = tag_records_from_json(user_input[CONF_RAW_JSON])
                for record in records:
                    _validate(record)
            except InvalidTagKeys:
                errors["base"] = "invalid_json"
            else:
                if len(records) != 1:
                    errors["base"] = "no_keys" if not records else "one_tag_only"
                else:
                    record = records[0]
                    if record.device_id and record.device_id != entry.unique_id:
                        return self.async_abort(reason="wrong_tag")
                    return self.async_update_reload_and_abort(
                        entry,
                        data_updates={**_entry_data(record), CONF_DEVICE_ID: entry.data.get(CONF_DEVICE_ID)},
                    )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=PASTE_SCHEMA,
            errors=errors,
            description_placeholders={"portal_url": PORTAL_URL},
        )

    async def _async_offer(self, records: list[TagRecord]) -> ConfigFlowResult:
        configured = self._async_current_ids(include_ignore=False)
        self._records = {}
        for record in records:
            uid = _unique_id(record)
            if uid not in configured:
                self._records[uid] = record
        if not self._records:
            return self.async_abort(reason="already_configured")
        if len(self._records) == 1:
            return await self._async_create(next(iter(self._records.values())))
        return await self.async_step_pick()

    async def _async_create(self, record: TagRecord) -> ConfigFlowResult:
        await self.async_set_unique_id(_unique_id(record))
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title=record.name,
            data=_entry_data(record),
            options={CONF_AWAY_AFTER: DEFAULT_AWAY_AFTER},
        )


class SmartTagOptionsFlow(OptionsFlow):
    """Change how quickly a tag counts as away."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data={CONF_AWAY_AFTER: int(user_input[CONF_AWAY_AFTER])})
        schema = probatio.Schema(
            {
                probatio.Required(
                    CONF_AWAY_AFTER,
                    default=self.config_entry.options.get(CONF_AWAY_AFTER, DEFAULT_AWAY_AFTER),
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=MIN_AWAY_AFTER,
                        max=MAX_AWAY_AFTER,
                        step=30,
                        unit_of_measurement="s",
                        mode=NumberSelectorMode.BOX,
                    )
                )
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
