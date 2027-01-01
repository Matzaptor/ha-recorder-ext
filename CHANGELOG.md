# Changelog

All notable changes to this project will be documented here.

Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
Versioning follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

---

## [Unreleased]

---

## [2.8.1] — 2027-01-01

### Fixed

- **Reconfigure** now changes the exclusion filters even after they have been saved in the options.
  It showed the ones entered at setup, and what it saved was overridden by the options.

---

## [2.8.0] — 2027-01-01

### Added

- **The history follows a renamed entity.** When an `entity_id` is changed in Home Assistant, what
  was recorded moves to the new one, as in Home Assistant's own recorder. Renames made before this
  version was installed are not applied. Histories are never merged: a new `entity_id` that is
  already recorded is left alone, with a warning.

### Fixed

- The diagnostics download reports the exclusion filters in effect. It showed the ones entered at
  setup even after they had been changed in the options; recording itself was not affected.

---

## [2.7.0] — 2026-12-26

### Changed

- **Home Assistant 2026.3.0 or later is now required** (previously 2025.8.0). Home Assistant runs on
  Python 3.14 since 2026.3, and that is what the integration is tested on. On an older version,
  stay on 2.6.0.
- Tests use `pytest-homeassistant`, the test package published by Home Assistant, on Python 3.14
  only. No change in behaviour compared with 2.6.0.

---

## [2.6.0] — 2026-12-20

Schema version 3: a migration adds one index to `observations` the first time the new version
starts. It is created while Home Assistant starts and setup waits for it. On a large database this
takes minutes (about 7 minutes for 10 million rows on a Raspberry Pi 4 with an SD card), so create
it beforehand and the migration will only record the new version. On MariaDB:

```sql
CREATE INDEX IF NOT EXISTS idx_obs_entity_field_first
  ON observations (entity_pk, field(64), first_seen) ALGORITHM=INPLACE LOCK=NONE;
```

MySQL 8 does not accept `IF NOT EXISTS` on `CREATE INDEX`. Check that the index is absent, then
create it:

```sql
SELECT COUNT(*) FROM information_schema.STATISTICS
  WHERE table_schema = DATABASE() AND table_name = 'observations'
    AND index_name = 'idx_obs_entity_field_first';
-- only when it returns 0:
CREATE INDEX idx_obs_entity_field_first
  ON observations (entity_pk, field(64), first_seen) ALGORITHM=INPLACE LOCK=NONE;
```

On MySQL/MariaDB the build writes sort files to the server's temporary directory. If that is too
small (a 64 MB `tmpfs` is, for a large table) the statement fails with `Temporary file write
failure`. The integration then still starts: it logs a warning with the statement and the history
actions stay slow until the index exists. Point `tmpdir` at a directory on disk, or create the index
from a server with room, and run the statement again.

On PostgreSQL:

```sql
CREATE INDEX IF NOT EXISTS idx_obs_entity_field_first
  ON observations (entity_pk, field, first_seen);
```

### Added

- **`ha_recorder_ext.get_history` and `ha_recorder_ext.get_attribute_history` actions** read the
  recorded history of one entity, as its state or as one attribute, between two points in time
  ([#111](https://github.com/Matzaptor/ha-recorder-ext/issues/111)). Unlike `recorder.get_history`
  they go back as far as the data is kept, return attributes, report the total number of changes
  and a summary of the whole period (first and last value; minimum, maximum and time-weighted
  average for numbers; time in each value otherwise), can be paged with `next_start`, and can be
  called by users who are not administrators, within the entities they may read. They work on
  SQLite, MySQL/MariaDB and PostgreSQL. See *Reading the recorded history* in the README.
- Index `idx_obs_entity_field_first` on `observations (entity_pk, field, first_seen)`, which the
  history actions use to read one field in time order.

---

## [2.5.4] — 2026-12-16

No schema change and no migration.

### Fixed

- **An import could duplicate the latest changes.** Observations still waiting in the queue were
  not visible to the importer, which inserted them again. The queue is now written first.
- **Reloading or removing the integration while it was writing could hang forever.** The flush
  loop was cancelled inside its transaction, which kept the database locked and left the final
  flush waiting for it.
- **A running import was not cancelled on unload or reload** and went on writing to a closed
  database ([#93](https://github.com/Matzaptor/ha-recorder-ext/issues/93)).
- **A database connection or pool stayed open when setup failed** on a migration or schema check,
  adding one at every retry ([#92](https://github.com/Matzaptor/ha-recorder-ext/issues/92)).
- **Import actions ignored the UTC offset in `start_date` and `end_date`.** Offsets are now
  converted, and a value without one is read in the Home Assistant time zone instead of UTC. An
  unreadable date is reported as a validation error
  ([#91](https://github.com/Matzaptor/ha-recorder-ext/issues/91)).
- **PostgreSQL: one rejected value silently discarded the whole flush batch**, which was still
  reported as written. Each entity change is now written under its own savepoint, so only the
  rejected one is lost ([#90](https://github.com/Matzaptor/ha-recorder-ext/issues/90)).

### Changed

- Releases now ship `ha_recorder_ext.zip`, which is what gets downloaded on install and update.
- The code is formatted and linted with ruff and passes strict mypy, and CI checks both.
- Development now happens on `main`; added a security policy and templates for issues and pull
  requests, and pinned all GitHub Actions to commit SHAs.
- CI runs the storage contract tests against real MariaDB, MySQL and PostgreSQL servers, and
  enforces a minimum test coverage.
- `quality_scale.yaml` now reports the real state of every rule
  ([#94](https://github.com/Matzaptor/ha-recorder-ext/issues/94)).
- The reconfigure form describes its fields.

---

## [2.5.3] — 2026-12-14

### Changed

- Maintenance release with CI changes only: Dependabot for GitHub Actions, a weekly test run
  against the latest upstream releases, and updated actions (`actions/checkout` 7,
  `actions/setup-python` 7, `hassfest`). The integration code is the same as in 2.5.2: no
  schema change and no migration.

---

## [2.5.2] — 2026-11-03

### Fixed

- **The *Recording* and *Recording problem* sensors wrote a new state to Home Assistant's own
  recorder on every flush.** Their attributes included values that change at each flush cycle
  (`queue_size`, `last_flush`, `last_successful_write`), so every flush (every 30 s by default,
  about 2,880 times a day) produced a `state_changed` event and a new row in the native
  recorder, even though the sensors' on/off state never changed. These three attributes were
  removed from the entities; the same values are still available in the diagnostics download.
  The attributes that remain only change when something actually happens (a write failure, or
  an options change).

### Removed

- Leftover `custom_components/ha_recorder_ext/icon.png`, an identical copy of
  `brand/icon.png`. Home Assistant only reads the icon under `brand/`.

---

## [2.5.1] — 2026-10-20

### Security

- **The two import services were callable by any Home Assistant user, not only administrators.**
  `import_from_recorder` and `import_from_external_db` were registered with
  `hass.services.async_register`. Because `import_from_external_db` accepts an arbitrary
  `db_path` or database host and credentials from the caller, a non-admin user could make Home
  Assistant open files on disk and connect to hosts of their choosing. Both services are now
  registered with `async_register_admin_service`, which rejects non-admin users with
  `Unauthorized`. Calls without a user context (automations, scripts, the system itself) are
  unaffected, as for every admin-only Home Assistant service. Added tests for the rejected
  non-admin and allowed admin cases, and a note in the README's Security section. Reported
  during the `hacs/default` submission review (hacs/default#9357); closes #74.

---

## [2.5.0] — 2026-10-10

### Added

- **`Recording problem` binary sensor and a Repairs issue for failing writes.** A database that
  rejected every write used to be invisible: the *Recording* sensor only reflects that the flush
  loop is alive, and `last_flush` advanced even when a transaction committed nothing (this is how
  the PyMySQL 1.2 incompatibility fixed in 2.4.11 went unnoticed). The coordinator now tracks write
  health, and after 3 consecutive failed flushes by default (about 90 s at the default flush
  interval) the new diagnostic `binary_sensor` (`problem` device class) turns on and a *Repairs* issue is raised.
  Both clear automatically on the first successful flush. A flush counts as failed only when
  nothing was stored (begin/commit error, or every snapshot of the batch failed), so a few
  individually rejected observations do not latch the problem.
  Attributes: `consecutive_failed_flushes`, `failed_snapshots_total`, `dropped_snapshots_total`,
  `last_error_type`, `last_error_at`, `last_successful_write`, `queue_size`. Only the exception
  class name is exposed, never the message (database errors can contain host names or queries).
- Diagnostics now include the same write-health fields.
- New option **Failed flushes before alert** (`failed_flush_threshold`, default 3, range 1-20) in
  the options flow. The threshold counts flushes while the flush interval is configurable, so the
  alert delay is this value times the flush interval.

### Changed

- The coordinator now notifies its entities after every flush, so the *Recording* sensor
  attributes (`queue_size`, `last_flush`) are refreshed instead of staying at their last
  import/stop value.
- Snapshots discarded because the queue is full are now counted (`dropped_snapshots_total`)
  instead of only being logged.
- `quality_scale.yaml`: `repair-issues`, `entity-category` and `entity-device-class` are now `done`.

## [2.4.11] — 2026-10-10

### Fixed

- **MySQL/MariaDB backend failed on every write with `TypeError: 'str' object is not callable`
  after PyMySQL 1.2.** PyMySQL 1.2 replaced `converters.escape_bytes_prefixed` with a placeholder
  string, but `aiomysql` still calls it to escape any `bytes` query parameter. The backend passed
  every UUID (`BINARY(16)` columns) as raw `bytes`, so `get_or_create_entity` and all following
  queries failed. UUIDs are now passed as 32-character hex strings and converted server-side with
  `UNHEX(%s)`, which yields the same 16 bytes. No schema change and no migration: existing data is
  matched and written exactly as before. Reads are unchanged. Only the MySQL backend is affected.

## [2.4.10] — 2026-08-31

### Fixed

- **No retrofit path for observation indexes on an already-initialized database.** All four
  backends only ever created the `observations` indexes (including the composite
  `(entity_pk, field, last_seen DESC)` index the deduplication hot path relies on) on a fresh
  schema (`schema_version 0 → 1`); `_MIGRATIONS` was empty everywhere, so a database that reached
  `schema_version 1` without them had no way to get them later. This mattered concretely for
  MySQL/MariaDB: any database initialized before v2.4.7 (see that entry) could have been left
  with zero secondary indexes on `observations`, degrading `get_latest_observation` and
  `has_observations_in_range` to full table scans, with no automatic recovery. Added a
  `schema_version 2` migration to SQLite, PostgreSQL, DuckDB, and MySQL that re-runs each
  backend's existing idempotent index-creation logic — a cheap no-op on the first three (their
  `CREATE INDEX IF NOT EXISTS` was never broken), and the actual fix on MySQL, where the
  fresh-init `information_schema.STATISTICS`-checked creation loop is now shared (via a new
  `_ensure_indexes()` helper) between the fresh-schema path and this migration. Added regression
  tests on all four backends verifying a `schema_version 1` database without indexes gets all
  three created and is bumped to `schema_version 2` on the next `initialize()`.

## [2.4.9] — 2026-08-29

### Fixed

- **README documentation gaps.** Three issues from the same review round:
  - `start_date` for `import_from_recorder` was documented as defaulting to "2 years ago"; the
    code actually passes `None` and fetches the earliest available state with no bound —
    `services.yaml` already described this correctly, only the README was stale.
  - `exclude_attributes` was missing from both service parameter tables
    (`import_from_recorder` and `import_from_external_db`) even though both services accept it.
  - The README documented only the *Import in progress* binary sensor; a new **Entities**
    section now also documents the **Recording** sensor and both sensors' attributes, verified
    directly against `binary_sensor.py`.

  Screenshots are still not included — out of scope here, since it requires a running Home
  Assistant instance to capture them from. Reported during the `hacs/default` submission review
  (hacs/default#9357); closes #57.

## [2.4.8] — 2026-08-29

### Fixed

- **MySQL backend: cursor leak in `_execute()`.** Unlike `_fetchone()`, `_execute()` acquired a
  cursor with a bare `await conn.cursor()` and returned it to the caller without ever closing
  it. None of its three callers (`insert_observation`, `update_last_seen`,
  `get_or_create_entity` — the busiest code path in the whole backend, one call per observation
  flush) used the returned cursor, so it just accumulated against the connection for the life of
  the process. `_execute()` now acquires its cursor with `async with`, matching `_fetchone()`'s
  existing pattern, and returns `None`. Verified directly against the real code with mocked
  `aiomysql`: every `_execute()` call now enters and exits its cursor context exactly once.
  Reported during the `hacs/default` submission review (hacs/default#9357); closes #55.

## [2.4.7] — 2026-08-29

### Fixed

- **MySQL: observation indexes were never created on real MySQL servers.** `_SQL_CREATE_INDEXES`
  used `CREATE INDEX IF NOT EXISTS`, which MariaDB accepts but MySQL does not — all three
  statements failed with a parse error, and the handler only recognized errno 1061 (duplicate
  key name) as ignorable, silently swallowing the actual MySQL syntax error as a generic
  warning. On real MySQL 8+ deployments, `observations` shipped with no secondary indexes at
  all, and `get_latest_observation` / `has_observations_in_range` — both hot paths, called on
  every state change and on every row during an import — became full table scans on a table
  designed to reach millions of rows. Each index's existence is now checked against
  `information_schema.STATISTICS` first, with a bare `CREATE INDEX` (no `IF NOT EXISTS`) issued
  only when absent. Verified directly against the real code with mocked `aiomysql`: an
  already-existing index is skipped without attempting `CREATE INDEX`, and a fresh schema
  creates all three. Added `test_initialize_skips_index_creation_when_already_exists` covering
  the case the old tests never exercised (they only simulated a schema where nothing exists
  yet). Reported during the `hacs/default` submission review (hacs/default#9357); closes #53.

## [2.4.6] — 2026-08-29

### Fixed

- **Emptying an exclude list in the options flow silently disabled the filter instead of
  preserving the setup-time value, contradicting the UI's own promise.** All three exclude
  fields say "Leave empty to keep the current setting," but the options flow wrote
  `user_input.get(CONF_EXCLUDE_*, [])` unconditionally; an empty list is still a present key, so
  it always won over the setup-time value in `_effective()`'s fallback (`opts.get(key,
  data.get(key, []))`). Clearing a field in the UI silently turned that filter off instead of
  falling back to what was configured at setup. The options flow now omits a field's key
  entirely when the submitted value is empty, so `_effective()`'s existing fallback actually
  takes effect — matching the documented behavior instead of the UI text needing to change to
  match the code. Updated a test that asserted the old (buggy) behavior and added an end-to-end
  regression test: a setup-time exclusion survives being left blank in the options flow.
  Reported during the `hacs/default` submission review (hacs/default#9357); closes #56.

## [2.4.5] — 2026-08-29

### Fixed

- **Database password shown in plaintext in the reconfigure flow.** `CONF_DB_PASSWORD` rendered
  as an ordinary visible text box, and the reconfigure step passed the *already stored* password
  back in as the form default — the saved secret was printed on screen every time a user
  reconfigured the integration. The field now uses a `TextSelector` with
  `TextSelectorType.PASSWORD` (matching the pattern `services.yaml` already used for the same
  conceptual field), and is never prefilled with the stored value on reconfigure. Leaving the
  field blank on reconfigure now keeps the password already on file instead of overwriting it
  with an empty string — the only way to "not change it" now that it's never shown. Added two
  tests covering both: the field's reconfigure default is empty, and submitting a blank password
  preserves the stored one. Reported during the `hacs/default` submission review
  (hacs/default#9357); closes #52.

## [2.4.4] — 2026-08-29

### Fixed

- **`create_backend()` blocked the event loop with a synchronous `mkdir`.** The SQLite branch
  called `path.parent.mkdir(parents=True, exist_ok=True)` directly; this function runs from
  `async_setup_entry` and from `_test_backend` in the config flow, in both cases with no
  executor — on a network-mounted config directory or a slow disk this stalls Home Assistant's
  entire event loop. Directory creation now happens inside `SQLiteBackend.initialize()` (already
  `async def`), wrapped in `asyncio.get_running_loop().run_in_executor(...)`; `create_backend()`
  itself no longer touches the filesystem, only resolves the path. Verified directly: the
  directory does not exist before `initialize()` and does after, with a real `aiosqlite`
  connection opened successfully in between. Reported during the `hacs/default` submission
  review (hacs/default#9357); closes #54.

## [2.4.3] — 2026-08-29

### Fixed

- **Unreachable `import duckdb` shipped 11KB of dead code that would fail the instant it was
  ever actually imported.** `storage/duckdb.py` had a top-level `import duckdb`, but `duckdb`
  is not a declared requirement (the backend is intentionally disabled, see `factory.py` and
  the CHANGELOG entry for item 30). Nothing in the reachable production code path imports this
  module today, but anything that did — an IDE, a static analysis tool, a future refactor — would
  crash immediately for every user, none of whom have `duckdb` installed. The `duckdb` import is
  now `TYPE_CHECKING`-only at module level, with a real import deferred to the one place that
  actually opens a connection (`DuckDBBackend.initialize()`); this mirrors the existing lazy-import
  pattern `factory.py` already uses for the optional `aiomysql`/`asyncpg` backends. Also fixed
  `tests/components/ha_recorder_ext/test_backends.py`'s `_DUCKDB_AVAILABLE` skip-detection, which
  used to infer availability from whether importing `DuckDBBackend` itself failed — that import
  always succeeds now, so it checks for the real `duckdb` package directly instead. Reported
  during the `hacs/default` submission review (hacs/default#9357); closes #58.

---

## [2.4.2] — 2026-08-29

### Fixed

- **Missing minimum Home Assistant version declaration.** `config_flow.py` subclasses
  `config_entries.OptionsFlowWithReload`, evaluated at module import time; that class does not
  exist before Home Assistant 2025.8.0. With no floor declared, the integration was offered to
  every Home Assistant version, and on anything older the config flow module failed to import
  with an `AttributeError` that pointed nowhere useful. Added `"homeassistant": "2025.8.0"` to
  `hacs.json` — **not** `manifest.json`: hassfest explicitly rejects a `homeassistant` key in a
  custom integration's manifest (`extra keys not allowed`), a known discrepancy since
  [hacs/documentation#44](https://github.com/hacs/documentation/issues/44); `hacs.json` is the
  key HACS itself reads to warn about incompatible installs. Everything else the integration
  uses sits below that floor already (`entry.runtime_data` needs 2024.6.0,
  `_get_reconfigure_entry` needs 2024.11.0). Reported during the `hacs/default` submission
  review (hacs/default#9357); closes #51.

---

## [2.4.1] — 2026-07-19

### Added

- **`hacs/action` and `hassfest` validation** now run in CI on every push/PR to `dev/main`
  (`.github/workflows/hacs-validate.yml`), required ahead of a `hacs/default` submission.

### Fixed

- **Hassfest validation failure**: `importer.py` conditionally imports
  `homeassistant.components.recorder` (only when the `import_from_recorder` service runs,
  already guarded by `try`/`except ImportError`), but `manifest.json` did not declare it. Added
  to `after_dependencies` rather than `dependencies`, since the native recorder must not be
  forced to load just because this integration is set up — only ordered after it if the user
  has it enabled.
- **HACS validation failure**: `hacs.json`'s `icon` key is rejected by the current HACS schema
  now that brand images are inline (`custom_components/ha_recorder_ext/brand/`, added in
  v2.4.0); removed rather than kept as a fallback.
- **Hassfest manifest ordering**: `manifest.json` keys are now sorted `domain`, `name`, then
  strict alphabetical order, as hassfest requires.

---

## [2.4.0] — 2026-07-12

### Added

- **Inline brand icon** at `custom_components/ha_recorder_ext/brand/icon.png`. Since Home
  Assistant 2026.3, `home-assistant/brands` no longer accepts pull requests for
  `custom_integrations/*` and auto-closes them, directing contributors to ship brand images
  inside the integration itself instead; Home Assistant serves them locally through
  `/api/brands/integration/ha_recorder_ext/...` with no `manifest.json` changes required. This
  is what makes the integration's icon actually appear under **Settings → Devices & Services**.
  The existing `hacs.json` `icon` field is left unchanged as a fallback, since the HACS panel
  itself does not yet read local brand icons ([hacs/integration#5171](https://github.com/hacs/integration/issues/5171)).

---

## [2.3.1] — 2026-07-09

### Fixed

- **Home Assistant now warns that this integration's update listener should be replaced
  ("has an update listener and should use it for scheduling a reload"), an error starting in
  HA 2026.12.** The integration paired a generic `entry.add_update_listener()` callback that
  just called `hass.config_entries.async_reload()` with two flows that already reload
  themselves — the options flow (via `async_create_entry`) and the reconfigure step (via
  `async_update_reload_and_abort()`) — risking a double reload/race on save. The manual
  listener is removed; the options flow now subclasses `config_entries.OptionsFlowWithReload`,
  which reloads on its own after saving, and the reconfigure step already reloaded on its own.

### Changed

- **Minimum supported Python bumped from 3.12 to 3.13** (`pyproject.toml`, CI matrix,
  `CONTRIBUTING.md`/README dev-setup instructions). Home Assistant itself dropped Python 3.12
  support in core release `2025.2.0`, and `OptionsFlowWithReload` (used by the fix above) only
  exists in HA releases that already require Python ≥3.13 — no installable Home Assistant
  release runs on Python 3.12 and has this class, so a `test (3.12)` CI job could never again
  reflect a real, current Home Assistant install. The CI matrix now runs `3.13` (required) and
  `3.14` (experimental, unchanged).

---

## [2.3.0] — 2026-07-09

### Added

- **`import_from_recorder` and `import_from_external_db` gained a new `exclude_attributes`
  service field**, symmetric to the existing `exclude_entities` field. It merges with the
  `exclude_attributes` configured on the integration rather than replacing it.

### Changed

- **`import_from_recorder` and `import_from_external_db` now respect the integration's
  configured `exclude_domains`, `exclude_entities`, and `exclude_attributes` filters**, instead
  of ignoring them entirely as before. When `entity_ids` is left empty, the configured
  `exclude_domains`/`exclude_entities` are applied to the resolved entity list exactly as they
  are for live acquisition, unioned with any per-call `exclude_entities`. When `entity_ids` is
  set explicitly, that list is treated as a deliberate scope and bypasses the configured
  domain/entity excludes — only a per-call `exclude_entities` still trims it. The configured
  `exclude_attributes` always apply, merged with the new per-call `exclude_attributes`,
  regardless of how `entity_ids` was resolved.
- **The `exclude_domains`, `exclude_entities`, and `exclude_attributes` filters (setup, reconfigure,
  and options steps of the config flow) are now real list fields instead of comma-separated text.**
  `exclude_entities` uses Home Assistant's entity picker (`entity` selector, `multiple: true`);
  `exclude_domains` and `exclude_attributes` use a free-form multi-value text selector (`text`
  selector, `multiple: true`), since domains and attribute names have no HA entity-registry
  backing. The config entry `data`/`options` storage format (`list[str]`) is unchanged — only the
  UI input widget changed, so no migration is needed for existing entries. The `services.yaml`
  fields for `import_from_recorder` / `import_from_external_db` already used a native list
  selector and required no changes.

---

## [2.2.2] — 2026-07-09

### Fixed

- **Critical: `import_from_recorder` (no explicit `entity_ids`) silently imported nothing on
  any Home Assistant version using the normalized recorder schema (2023.4+).**
  `RecorderImporter._fetch_all_entity_ids()` queried `States.entity_id` directly — but in the
  modern schema that column is HA's own `UNUSED_LEGACY_COLUMN`, always `NULL` on every real row
  (entity IDs live in `states_meta` now, joined via `metadata_id`). `SELECT DISTINCT
  States.entity_id` therefore always returned exactly one bogus entity: `None`. That `None` was
  then passed straight to `get_significant_states(entity_ids=[None])`, which legitimately
  returns nothing — so the import completed "successfully" with `0 inserted, 0 skipped` and no
  error at all, looking indistinguishable from a genuinely empty recorder. Confirmed live: a
  recorder with 443 real entities and ~282k state rows reported `starting — 1 entities` and
  imported zero rows. `import_from_external_db` was never affected — it already correctly reads
  `entity_id` from `states_meta` via `ExternalRecorderReader`. Now queries `StatesMeta.entity_id`
  instead, matching the reader's existing, correct approach.

---

## [2.2.1] — 2026-07-08

### Fixed

- The per-entity heartbeat log introduced in 2.1.6 only fired after an interval was
  actually inserted, never after a dedup skip — the skip branch `continue`d before
  reaching the heartbeat check. This meant an entity whose intervals had *already*
  been imported (the normal case when idempotently resuming or re-running an import
  over a previously-covered time range) produced no progress output at all, no matter
  how long it took, defeating the exact "never go silent" guarantee 2.1.6 was meant to
  provide. Confirmed live: `sensor.system_monitor_memory_free` ran for 10m45s with
  `0 inserted, 5247 skipped` and zero log lines in between. The heartbeat check now
  runs after both the insert and skip branches.

---

## [2.2.0] — 2026-07-08

### Added

- `import_from_recorder` and `import_from_external_db` now accept an `exclude_entities`
  parameter: a list of entity IDs to skip, applied after `entity_ids` resolves to a
  list (whichever way it was produced — explicit or fetched from the source). Lets you
  drop a single noisy, high-volume entity (e.g. a device tracker recording near-continuous
  changes) from a call without having to enumerate every other entity in `entity_ids`.

---

## [2.1.6] — 2026-07-08

### Added

- `import_from_recorder`/`import_from_external_db` now log an INFO-level heartbeat at
  most once every 30 seconds while working through a single entity's intervals. A
  high-cardinality entity (e.g. a noisy BLE/GPS tracker whose value changes on nearly
  every reading, defeating RLE compression) can have hundreds of thousands of
  intervals, each needing its own sequential read+write round trip against the
  destination database — that can legitimately take hours, and previously produced
  nothing in the log between the "processing X" line at the start and the
  "X — N inserted, M skipped" line at the very end. Confirmed live: a single
  `device_tracker` entity with 95,281 states in one day-sized chunk ran for 3+ hours
  with no log output at all, indistinguishable from a genuine hang even though it was
  actually still working (no timeout ever fired, since each individual query was
  completing normally — it was simply an enormous number of them, one at a time). The
  heartbeat is time-based, not count-based, so it stays silent for normally sized
  entities and never goes fully quiet regardless of how large one entity turns out to be.

---

## [2.1.5] — 2026-07-07

### Fixed

- **Critical: the live recording flush loop and an in-progress import could corrupt
  each other's database connection.** All three storage backends (`SQLiteBackend`,
  `MySQLBackend`, `PostgreSQLBackend`) keep the current transaction on shared instance
  state (`self._conn` / `self._in_transaction`). The periodic flush loop and the import
  service both hold a reference to the *same* backend instance and run concurrently —
  if the flush loop had a transaction open via `begin()` at the same moment an import
  call ran, the import call would see `self._in_transaction == True` and reuse the
  flush's connection, believing it already owned it. For MySQL this corrupted the wire
  protocol outright (`RuntimeError: readexactly() called while another coroutine is
  already waiting for incoming data`), which desynced the connection for everything
  that followed, cascading into a wave of unrelated `AssertionError`s in
  `get_or_create_entity` for the live flush's own writes. For SQLite/PostgreSQL the
  same race is more insidious: a write can silently end up committed or rolled back as
  a side effect of a transaction it was never part of.
  All three backends now serialize access with an `asyncio.Lock`, held for the whole
  `begin()...commit()`/`rollback()` span. Only the task that itself opened the
  transaction may bypass the lock for its own follow-up calls (avoiding
  self-deadlock); every other caller waits its turn.

---

## [2.1.4] — 2026-07-07

### Fixed

- Audited every `except` block in the integration for silent failures. Two were
  found: `RecorderImporter._fetch_all_entity_ids()` and `_fetch_earliest_state_time()`
  silently returned an empty result (`[]` / `None`) if the `homeassistant.components.recorder`
  import failed, with no log line at all — reported identically to a genuinely empty
  recorder. Both now log an ERROR first, matching the sibling `_fetch_states()` method,
  which already did this correctly.
- `MySQLBackend`'s index-creation step caught *any* exception and unconditionally
  logged it at DEBUG as "may already exist" — including real failures (e.g. permission
  denied) that have nothing to do with the index already being there. It now checks the
  actual MySQL error code (1061, duplicate key name) and only stays quiet for that
  specific, expected case; anything else is now logged at WARNING.

---

## [2.1.3] — 2026-07-07

### Fixed

- **Critical: `MySQLBackend` leaked a pooled connection on every non-transactional
  write.** `_execute()` acquired a connection with `pool.acquire()` and released it
  with a direct `conn.close()` instead of `pool.release(conn)`. Closing a
  pool-acquired connection directly does not tell the pool it's free — the pool's
  internal accounting keeps counting it as in use, permanently shrinking available
  capacity by one on every call. `begin()`/`commit()`/`rollback()` (the live
  recording flush transaction) had the identical bug. With the default pool size,
  the pool would fully exhaust after roughly 10 such calls — at which point the next
  `pool.acquire()` call blocked forever, with **no timeout protecting it** (2.1.1
  only wrapped the query itself, not acquiring the connection to run it on) and no
  query ever reaching the server to explain why. This is what a real stuck import
  looked like: confirmed live against MariaDB, `SHOW FULL PROCESSLIST` showed nothing
  on either server, because the code never got far enough to send a query at all.
  `_execute()`, `begin()`, `commit()`, and `rollback()` now all properly acquire
  through a shared helper and release back to the pool via `pool.release()`.
- Acquiring a connection from the pool is now itself wrapped in a 10s timeout, so a
  genuinely exhausted pool (leaked or otherwise) raises a clear, loggable
  `TimeoutError` instead of hanging forever.
- `PostgreSQLBackend` did not have this bug — its `commit()`/`rollback()` already used
  `pool.release()` correctly, and its query timeout was already covered.

---

## [2.1.2] — 2026-07-07

### Fixed

- **Critical:** the periodic live-recording flush loop (`RecorderCoordinator._flush_loop`)
  called `_flush()` with no exception handling at all. `_flush()` in turn called
  `backend.begin()` unguarded. Before 2.1.1's timeout fixes, a dead backend connection
  during `begin()` would just hang the loop; after 2.1.1, the same dead connection now
  raises `TimeoutError` — which propagated straight out of `_flush_loop()`'s `while True`
  and killed the background task outright. Since nothing awaits that task, the only trace
  was a generic, easy-to-miss asyncio "Task exception was never retrieved" warning — live
  recording would then silently stop forever until the next Home Assistant restart.
  `_flush_loop()` now catches any exception from `_flush()` and retries on the next
  interval; `_flush()` itself now guards `begin()` (re-queueing the pending snapshots for
  the next cycle on failure, dropping and warning only if the queue is full) and
  `rollback()` (so a broken connection on the way out of a failed commit can no longer
  compound into an unhandled exception).
- `MySQLBackend.close()`, `PostgreSQLBackend.close()`, and both MySQL/PostgreSQL external
  reader `close()` methods now also time out (10s) instead of potentially hanging forever
  themselves — a stuck close() could otherwise block Home Assistant shutdown/unload or
  mask whatever error the caller was already handling in a `finally` block.

---

## [2.1.1] — 2026-07-07

### Fixed

- The 2.1.0 network-timeout fix only covered the *read* side of `import_from_external_db`
  (the external MySQL/PostgreSQL readers). The *write* side — `MySQLBackend` and
  `PostgreSQLBackend`, this integration's own storage backends, used by every import and
  by the live recording flush — had the identical gap: no connect timeout, no query
  timeout. A dead connection or network blip while writing observations (not just while
  reading from an external source) hung the import (and potentially live recording)
  forever, with no error and no visible query anywhere. `MySQLBackend` now sets a 10s
  connect timeout on its pool and wraps every query in a 300s timeout; `PostgreSQLBackend`
  sets the same via `asyncpg`'s native `timeout`/`command_timeout` pool options.

---

## [2.1.0] — 2026-07-07

### Fixed

- `import_from_external_db` log lines were always prefixed `import_from_recorder:`,
  even when that service — not `import_from_recorder` — was the one running. Both
  importers now log under a prefix that matches the service actually in use.

### Added

- An additional INFO-level progress line is now logged every 25 entities processed
  within a single day-sized chunk, so a calendar day with unusually heavy volume
  shows visible forward progress instead of going quiet between the once-per-chunk
  summary lines.
- Failures while fetching a chunk's states or importing one entity are now logged
  with full context (chunk date range, entity ID) before the error propagates, so
  an import failure is never silent.
- `import_from_external_db`'s MySQL and PostgreSQL readers now enforce a 10s
  connect timeout and a 300s per-query timeout. Neither `aiomysql` nor `asyncpg`
  times out by default, so a dead server or a network blip during a long-running
  query previously hung the import task forever with no error and no query visible
  on either database engine. DEBUG-level connect/close/fetch logging (row and
  entity counts, never credentials) was also added across all three external
  readers (SQLite, MySQL, PostgreSQL).
- `import_from_recorder` and `import_from_external_db` now reject a second call
  while one is already running, with a clear `ServiceValidationError`, instead of
  letting two imports race against the same backend. The guard reuses the existing
  `coordinator.is_importing` state (the same flag behind the *Import in progress*
  sensor) as the lock.

---

## [2.0.0] — 2026-07-07

### Changed

- **Breaking:** project renamed from `ha-logger-ext` ("HA Logger Extended") to
  `ha-recorder-ext` ("HA External Recorder"). The integration's actual role is an
  external, alternative recorder for Home Assistant — not a "logger" — and `ext`
  stands for "external", not "extended", since the exported data is not ML-only
  (Power BI and other analytics consumers are also in scope). The Home Assistant
  `DOMAIN` changed from `ha_logger_ext` to `ha_recorder_ext`; existing config
  entries do not migrate automatically. No migration path is provided, since no
  installations of the previous name existed at the time of this rename.
- The internal coordinator class `LoggerCoordinator` is renamed to
  `RecorderCoordinator` for the same reason.
- `import_from_recorder` / `import_from_external_db`: history import chunk size
  reduced from 7 days to 1 day. This bounds the worst-case single-query wait when
  importing from a large external database (the raw SQL path's `ORDER BY` over a
  joined table is often not covered by the recorder's default indexes, so large
  chunks could trigger an expensive filesort with no visible progress) and reduces
  wasted work if a restart interrupts an in-progress import.
- Added a per-chunk INFO-level progress log line (cumulative inserted/skipped
  counts) for `import_from_recorder`/`import_from_external_db`, so long-running
  imports show visible progress without needing debug logging.

---

## [1.2.0] — 2026-07-02

### Added

A second import service, `import_from_external_db`, brings in history from an external database holding a backup of a Home Assistant Recorder installation, not just the one attached to this HA instance. It works with SQLite, MySQL, or PostgreSQL as the source and is safe to run more than once over the same data.

---

## [1.1.3] — 2026-05-24

### Added

- `import_from_recorder` now emits per-entity structured log messages at DEBUG level;
  grep by entity ID to see exactly how many intervals were inserted or already present
- Per-chunk log downgraded from INFO to DEBUG; overall start/completion summary stays at INFO
- 6 new `caplog`-based tests covering INFO and DEBUG paths, including idempotency and empty-chunk edge cases

---

## [1.1.2] — 2026-05-07

### Fixed

- `import_from_recorder`: newer HA versions raise `ValueError: entity_ids must be provided` when `None` is passed to `get_significant_states`; the importer now resolves `entity_ids=None` by querying the recorder for all distinct entity IDs before entering the chunk loop

---

## [1.1.1] — 2026-05-07

### Fixed

- `duckdb`, `aiomysql`, `asyncpg` removed from mandatory `requirements` in `manifest.json`; only `aiosqlite` is installed automatically — resolves startup hang on Python 3.14 / ARM64 (e.g. HA Green) where no pre-built wheel exists for duckdb

### Changed

- CI: Python 3.14 re-added to the test matrix; DuckDB tests skipped automatically when the package is unavailable; optional dependencies split into `requirements-test-optional.txt`

---

## [1.1.0] — 2026-05-07

### Added

- `import_from_recorder` HA service: imports historical entity states from the built-in Recorder database into ha_logger_ext
  - 7-day sliding window chunks to keep memory footprint constant on large databases
  - RLE compression: consecutive equal values are merged into a single validity interval
  - Idempotent: existing observations detected via `has_observations_in_range` and skipped
  - Resumable: re-running after a crash skips already-imported time ranges and continues from the first gap
  - Attributes tracked per-field alongside state
  - Parameters: `start_date` (defaults to oldest recorder state), `end_date` (defaults to now), `entity_ids` (all optional)
  - Progress logged at INFO level
- `has_observations_in_range(entity_pk, field_name, start, end) -> bool` on `StorageBackend` ABC, implemented in all four backends (SQLite, DuckDB, MySQL, PostgreSQL)
- `services.yaml` with full field descriptions for the HA Developer tools UI
- 22 new tests: RLE unit tests, integration tests with real SQLite backend and mocked recorder, overlap detection, `None` start time handling
- Two `binary_sensor` entities exposed per config entry:
  - **Recording** (`mdi:database-clock`): `on` while the coordinator flush loop is running; attributes: `queue_size`, `last_flush`, `flush_interval_seconds`
  - **Import in progress** (`mdi:database-import`): `on` while `import_from_recorder` is running; attribute `last_import_intervals_inserted` available after completion
- Both sensors update in push mode via a coordinator listener mechanism (no polling)
- Integration's own entities are auto-excluded from being logged by the coordinator
- 11 new tests for binary sensors (141 total)

---

## [1.0.0] — 2026-05-07

### Added

- DuckDB backend (`duckdb` driver, sync API wrapped in asyncio executor): same schema, migration dispatcher, and deduplication semantics as SQLite; excellent for analytics and ML queries
- MySQL / MariaDB backend (`aiomysql`, connection pool, `INSERT IGNORE` for entity upsert, `%s` placeholders)
- PostgreSQL backend (`asyncpg`, connection pool, `ON CONFLICT DO NOTHING`, `$N` placeholders, `BYTEA` PKs)
- Config flow refactored to 3 steps: step 1 selects db_type only; step 2a (`embedded`) collects `db_path` and filters for SQLite/DuckDB; step 2b (`server`) collects host/port/name/user/password and filters for MySQL/PostgreSQL — no SQLite file is created if a server backend is chosen
- `strings.json` / `translations/en.json`: new steps `embedded` and `server` with full field labels and descriptions
- `manifest.json`: `duckdb>=0.10.0`, `aiomysql>=0.2.0`, `asyncpg>=0.29.0` added to requirements
- README: backend comparison table, 2-step setup documentation for embedded and server backends
- `test_backends.py`: DuckDB real integration tests (entity, observation, dedup, schema guard); MySQL and PostgreSQL factory tests with mocked drivers
- `test_storage.py`: updated MySQL/PostgreSQL factory tests to reflect real backend types instead of stale `NotImplementedError` stubs

### Changed

- `manifest.json`: version bumped to 1.0.0

---

## [0.3.0] — 2026-05-07

### Added

- Config flow DB validation: `_test_backend()` helper initialises and closes the backend before accepting a new entry; returns `cannot_connect` on failure and shows the error in the form
- Same validation applied to the reconfigure flow
- `strict-typing` enforced: `mypy --strict` added to `pyproject.toml`; `mypy>=1.5` added to `requirements-test.txt`
- Factory error paths: `create_backend` raises `ValueError` for unknown `db_type` and `NotImplementedError` for `mysql`/`postgresql`
- `TestSQLiteBackendEdgeCases`: close-before-initialize, idempotent initialize, schema already at current version, schema newer than integration (RuntimeError)
- `TestQueueBehavior`: queue-full during start drops snapshots without raising; queue-full on state-change drops events without raising
- `TestFlushRollback`: commit failure triggers rollback and keeps coordinator running
- Config flow range-violation tests: options flow rejects `flush_interval < 5` and `queue_max_size > 100 000`
- README: Diagnostics section with full key/value table; Options table extended with filter override fields

### Changed

- `quality_scale.yaml`: `exception-translations` and `strict-typing` promoted from `todo` to `done`
- Options section in README clarifies that filter values set in options override setup-time values
- CLAUDE.md: implementation status updated (steps 11–19 marked completed, step 20 remaining)

### Fixed

- `test_rollback_discards_writes`: missing `await b.close()` left an aiosqlite worker thread alive, causing the HA test fixture thread-leak assertion to fail

---

## [0.2.0] — 2026-05-07

### Added

- SQLite database now created in a dedicated `ha_logger_ext/` subdirectory under the HA config directory (default: `ha_logger_ext/ha_logger_ext.db`); parent directory is created automatically on first setup
- Schema migration dispatcher: module-level `_MIGRATIONS` dict maps each target version to an async migration function; adding a future migration requires only registering a function in the dict
- `diagnostics.py` extended: `last_flush` timestamp (UTC ISO 8601, `null` before first flush), `flush_interval`, and a dedicated `options` section alongside `config`
- `quality_scale.yaml` extended with Gold-level rules; entity/device/discovery rules marked `exempt` for this background service
- Integration icon (`icon.png`, 256×256 RGBA): database cylinder with analytics bar chart on HA blue background; shown in the HA integrations panel and picked up automatically by HACS
- `flush_interval` property on `LoggerCoordinator` for diagnostics and testing

### Fixed

- Migration loop bug: was always passing the original `current` version instead of `target - 1`, causing incorrect from-version in multi-step migrations
- `strings.json`: `reconfigure` step was nested at `config.reconfigure.reconfigure` instead of the correct `config.step.reconfigure`, inconsistent with `translations/en.json`
- `quality_scale.yaml`: duplicate keys (`docs-installation-instructions`, `reconfiguration-flow`, `repair-issues`) appeared in both Silver and Gold sections

### Changed

- README: default database path updated to `ha_logger_ext/ha_logger_ext.db`; Removal section updated accordingly; stale Known Limitations entry about filters removed (filters are editable via the options flow without re-installing)
- Filter configuration (exclude domains/entities/attributes) is now documented as editable via the options flow at any time

---

## [0.1.0] — 2026-05-06

### Added

- Initial integration scaffold: `manifest.json`, `const.py`, `config_flow.py`, `strings.json`
- UI-based setup via Home Assistant config flow (SQLite default)
- Entity and attribute filter configuration at setup time (`exclude_domains`, `exclude_entities`, `exclude_attributes`)
- Options flow for runtime-tunable performance settings (`flush_interval`, `queue_max_size`)
- `StorageBackend` ABC with explicit transaction support (`begin`/`commit`/`rollback`)
- SQLite backend via `aiosqlite` with WAL mode, FK cascade, typed value columns
- UUIDv7 primary keys (time-ordered, no integer overflow risk)
- Ten typed value columns: `str`, `int`, `float`, `bool`, `null`, `datetime`, `date`, `time`, `timedelta`, `json`
- Validity-range deduplication: repeated values extend `last_seen` instead of inserting duplicate rows
- Batch flush: all observations in one cycle committed in a single DB transaction
- Schema migration system with `schema_version` table; existing databases without the table are adopted at version 1
- `EVENT_HOMEASSISTANT_STOP` listener for graceful shutdown flush
- `diagnostics.py` for integration diagnostics in HA
- `quality_scale.yaml` targeting Bronze quality standard
- GitHub Actions CI matrix: Python 3.12, 3.13, 3.14
- 59 automated tests covering config flow, serialization, storage, deduplication, migrations, lifecycle, filters, and graceful shutdown

[Unreleased]: https://github.com/Matzaptor/ha-recorder-ext/compare/v2.8.1...HEAD
[2.8.1]: https://github.com/Matzaptor/ha-recorder-ext/compare/v2.8.0...v2.8.1
[2.8.0]: https://github.com/Matzaptor/ha-recorder-ext/compare/v2.7.0...v2.8.0
[2.7.0]: https://github.com/Matzaptor/ha-recorder-ext/compare/v2.6.0...v2.7.0
[2.6.0]: https://github.com/Matzaptor/ha-recorder-ext/compare/v2.5.4...v2.6.0
[2.5.4]: https://github.com/Matzaptor/ha-recorder-ext/compare/v2.5.3...v2.5.4
[2.5.3]: https://github.com/Matzaptor/ha-recorder-ext/compare/v2.5.2...v2.5.3
[2.5.2]: https://github.com/Matzaptor/ha-recorder-ext/compare/v2.5.1...v2.5.2
[2.5.1]: https://github.com/Matzaptor/ha-recorder-ext/compare/v2.5.0...v2.5.1
[2.5.0]: https://github.com/Matzaptor/ha-recorder-ext/compare/v2.4.11...v2.5.0
[2.4.11]: https://github.com/Matzaptor/ha-recorder-ext/compare/v2.4.10...v2.4.11
[2.4.10]: https://github.com/Matzaptor/ha-recorder-ext/compare/v2.4.9...v2.4.10
[2.4.9]: https://github.com/Matzaptor/ha-recorder-ext/compare/v2.4.1...v2.4.9
[2.4.1]: https://github.com/Matzaptor/ha-recorder-ext/compare/v2.4.0...v2.4.1
[2.4.0]: https://github.com/Matzaptor/ha-recorder-ext/compare/v2.3.1...v2.4.0
[2.3.1]: https://github.com/Matzaptor/ha-recorder-ext/compare/v2.3.0...v2.3.1
[2.3.0]: https://github.com/Matzaptor/ha-recorder-ext/compare/v2.2.2...v2.3.0
[2.2.2]: https://github.com/Matzaptor/ha-recorder-ext/compare/v2.2.1...v2.2.2
[2.2.1]: https://github.com/Matzaptor/ha-recorder-ext/compare/v2.2.0...v2.2.1
[2.2.0]: https://github.com/Matzaptor/ha-recorder-ext/compare/v2.1.5...v2.2.0
[2.1.5]: https://github.com/Matzaptor/ha-recorder-ext/compare/v2.1.4...v2.1.5
[2.1.4]: https://github.com/Matzaptor/ha-recorder-ext/compare/v2.1.2...v2.1.4
[2.1.2]: https://github.com/Matzaptor/ha-recorder-ext/compare/v2.1.0...v2.1.2
[2.1.0]: https://github.com/Matzaptor/ha-recorder-ext/compare/v2.0.0...v2.1.0
[2.0.0]: https://github.com/Matzaptor/ha-recorder-ext/compare/v1.2.0...v2.0.0
[1.2.0]: https://github.com/Matzaptor/ha-recorder-ext/compare/v1.1.3...v1.2.0
[1.1.3]: https://github.com/Matzaptor/ha-recorder-ext/compare/v1.1.2...v1.1.3
[1.1.2]: https://github.com/Matzaptor/ha-recorder-ext/compare/v1.1.1...v1.1.2
[1.1.1]: https://github.com/Matzaptor/ha-recorder-ext/compare/v1.1.0...v1.1.1
[1.1.0]: https://github.com/Matzaptor/ha-recorder-ext/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/Matzaptor/ha-recorder-ext/compare/v0.3.0...v1.0.0
[0.3.0]: https://github.com/Matzaptor/ha-recorder-ext/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/Matzaptor/ha-recorder-ext/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/Matzaptor/ha-recorder-ext/releases/tag/v0.1.0
