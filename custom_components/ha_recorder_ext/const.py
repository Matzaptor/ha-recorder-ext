from __future__ import annotations

DOMAIN = "ha_recorder_ext"

# Database config
CONF_DB_TYPE = "db_type"
CONF_DB_PATH = "db_path"
CONF_DB_HOST = "db_host"
CONF_DB_PORT = "db_port"
CONF_DB_NAME = "db_name"
CONF_DB_USERNAME = "db_username"
CONF_DB_PASSWORD = "db_password"

DB_TYPE_SQLITE = "sqlite"
DB_TYPE_DUCKDB = "duckdb"
DB_TYPE_MYSQL = "mysql"
DB_TYPE_POSTGRESQL = "postgresql"

# Backends that use a local file path (no server needed)
DB_TYPE_EMBEDDED = (DB_TYPE_SQLITE, DB_TYPE_DUCKDB)
# Backends that require server connection parameters
DB_TYPE_SERVER = (DB_TYPE_MYSQL, DB_TYPE_POSTGRESQL)

DEFAULT_DB_TYPE = DB_TYPE_SQLITE
DEFAULT_DB_PATH = "ha_recorder_ext/ha_recorder_ext.db"
DEFAULT_DUCKDB_PATH = "ha_recorder_ext/ha_recorder_ext.duckdb"
DEFAULT_DB_HOST = "localhost"
DEFAULT_DB_NAME = "ha_recorder_ext"
DEFAULT_MYSQL_PORT = 3306
DEFAULT_POSTGRESQL_PORT = 5432

# Filter config (stored as list[str] in config entry data)
CONF_EXCLUDE_DOMAINS = "exclude_domains"
CONF_EXCLUDE_ENTITIES = "exclude_entities"
CONF_EXCLUDE_ATTRIBUTES = "exclude_attributes"

# Performance options (stored in config entry options)
CONF_FLUSH_INTERVAL = "flush_interval"
CONF_QUEUE_MAX_SIZE = "queue_max_size"

DEFAULT_FLUSH_INTERVAL = 30  # seconds
DEFAULT_QUEUE_MAX_SIZE = 10_000  # max buffered snapshots before dropping

# Write health: this many consecutive failed flushes raise the "Recording
# problem" sensor and the Repairs issue. The delay before the alert is this
# number times the flush interval (about 90 s with the defaults).
CONF_FAILED_FLUSH_THRESHOLD = "failed_flush_threshold"
DEFAULT_FAILED_FLUSH_THRESHOLD = 3
ISSUE_RECORDING_FAILING = "recording_failing"

# A rename that fails is tried again, holding back what was queued after it,
# for at most this many flushes
RENAME_MAX_ATTEMPTS = 5

# Services
SERVICE_IMPORT_FROM_RECORDER = "import_from_recorder"
SERVICE_IMPORT_FROM_EXTERNAL_DB = "import_from_external_db"
SERVICE_GET_HISTORY = "get_history"
SERVICE_GET_ATTRIBUTE_HISTORY = "get_attribute_history"

# History actions
STATE_FIELD = "state"  # the field that holds an entity's state
DEFAULT_HISTORY_LIMIT = 300
MAX_HISTORY_LIMIT = 1000
