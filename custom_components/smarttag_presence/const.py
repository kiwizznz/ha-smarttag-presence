"""Constants for SmartTag Presence."""

from __future__ import annotations

DOMAIN = "smarttag_presence"

SERVICE_DATA_UUID = "0000fd5a-0000-1000-8000-00805f9b34fb"

CONF_DEVICE_ID = "device_id"
CONF_ENCRYPTION_KEY = "encryption_key"
CONF_PRIVACY_ID_SEED = "privacy_id_seed"
CONF_PRIVACY_ID_IV = "privacy_id_iv"
CONF_POOL_SIZE = "pool_size"
CONF_RAW_JSON = "raw_json"
CONF_TAGS = "tags"
CONF_AWAY_AFTER = "away_after"

PORTAL_URL = "https://my.smartthings.com/advanced"

DEFAULT_AWAY_AFTER = 600
MIN_AWAY_AFTER = 60
MAX_AWAY_AFTER = 7200

# How often the tracker re-reads Home Assistant's Bluetooth history. HA only calls back when an
# advert changes, so this is what keeps "last seen" fresh and turns presence off.
REFRESH_INTERVAL = 30

# After a restart, keep the restored state this long before reporting "away".
STARTUP_GRACE = 120

# While a tag is present, "last seen" moves on at most this often (seconds). It is exact once the
# tag is away. This keeps the recorder from storing a row every minute for every tag.
LAST_SEEN_MIN_STEP = 300
