# CLAUDE.md

## Project

Project name: `ha-recorder-ext`

This repository contains a Home Assistant custom integration intended to provide an external, alternative recorder optimized for Machine Learning and analytics datasets.

The goal is to collect Home Assistant entity state and attribute observations into a structured database schema designed for analytics, feature engineering, reproducible exports, and model training.

The project must be developed with the long-term objective of being compatible with Home Assistant standards and potentially acceptable as an official integration in the future, without depending on HACS-specific behavior.

## Language and style

- All source code, comments, docstrings, commit messages, test names, and technical documentation must be written in English.
- Keep the implementation simple, explicit, and maintainable.
- Prefer boring, standard, production-grade code over clever abstractions.
- Do not introduce unnecessary frameworks.
- Avoid premature optimization, but design the database layer with scalability and data-processing workloads in mind.
- Use clear naming. Names should describe business intent, not implementation tricks.
- Prefer explicit behavior over implicit magic.
- Do not write demo-quality code unless explicitly requested.

## Home Assistant integration model

This project is a Home Assistant custom integration.

The integration runs inside the Home Assistant process and must use Home Assistant's internal APIs.

Do not implement the production integration as an external WebSocket client connecting back to Home Assistant.

The integration must use:

- the `hass` object
- Home Assistant config entries
- Home Assistant event bus
- Home Assistant state machine
- Home Assistant lifecycle hooks
- official Home Assistant helpers and APIs where available

The production integration must not depend on local environment variables.

## Home Assistant integration standards

Follow Home Assistant development conventions as closely as possible.

The integration should be designed as a standard Home Assistant integration with:

- `custom_components/ha_recorder_ext/`
- `manifest.json`
- `__init__.py`
- `const.py`
- `config_flow.py`
- `strings.json`
- `services.yaml` if services are introduced
- `diagnostics.py` if diagnostics are useful
- `quality_scale.yaml` when appropriate
- tests under `tests/components/ha_recorder_ext/`

Prefer UI-based configuration through a config flow instead of YAML-only configuration.

The integration must be async-first and must not block the Home Assistant event loop.

Use Home Assistant helpers and APIs instead of ad-hoc implementations whenever possible.

## Target quality

Target Home Assistant "Bronze" quality as the initial baseline.

Prioritize:

- setup through the Home Assistant UI
- proper config flow validation
- clear error handling
- diagnostics support where useful
- automated tests for config flow and setup
- no blocking I/O in async code
- typed code
- stable migration path for future config/data schema changes

## Security requirements

Never commit secrets, tokens, API keys, local URLs, database passwords, or personal Home Assistant details.

The following files must remain local-only:

- `.env`
- `.env.*`
- `CLAUDE.local.md`
- local database files
- local Home Assistant tokens
- local Claude/Anthropic credentials
- local test credentials
- machine-specific configuration files

Do not log sensitive values.

Do not expose Home Assistant long-lived access tokens in errors, diagnostics, logs, tests, or documentation examples.

When generating examples, use placeholders only.

If Claude Code requires an Anthropic API key, configure it outside the repository through the local shell environment or Claude Code configuration.

## Configuration principles

The integration should be configured through Home Assistant config entries.

Configuration may eventually include:

- database backend
- database path, host, port, and database name
- database username and password where applicable
- entities to include or exclude
- attributes to include or exclude
- retention policy
- flush interval
- batch size
- schema migration options

Do not require users to configure:

- Home Assistant URL
- Home Assistant WebSocket URL
- Home Assistant long-lived access token

Those are not appropriate for an integration running inside Home Assistant.

## Core data model

This integration must not primarily persist raw Home Assistant events.

The primary dataset is based on entity state and attribute observations.

Each stored record should represent one observed value for one entity field over a validity interval.

A field may be:

- the entity state itself
- one entity attribute

Each persisted record should include at least:

- entity id
- field name
- value
- first inserted timestamp
- last seen timestamp

The storage layer must avoid inserting duplicate rows for repeated observations of the same value.

Deduplication must be applied against the latest stored value for the same entity id and field name.

If the latest stored value for the same entity id and field name is equal to the newly observed value, the integration must not insert a duplicate record. Instead, it should update the latest record's last seen timestamp.

If the value changed, the integration must insert a new record with a new validity interval.

Do not use a uniqueness rule based only on entity id, field name, and value across the entire history, because the same value may legitimately appear again after a different value.

Example:

- `temperature = 20`
- `temperature = 21`
- `temperature = 20`

The second `20` must create a new validity interval, not update the first historical `20`.

This compact validity-range representation is better suited for Machine Learning datasets and historical feature extraction than raw event streams.

## Database design goals

The database schema should be optimized for downstream Machine Learning and analytics workflows.

Design principles:

- preserve entity state and attribute observations where useful
- normalize where it improves querying and storage efficiency
- keep timestamps precise and timezone-safe
- store entity metadata separately from time-series observations where appropriate
- avoid schema designs that only mimic Home Assistant's default recorder tables
- support future database backends such as SQLite, MySQL, and PostgreSQL when practical
- keep backend-specific SQL isolated behind a storage abstraction
- design for reliable exports and reproducible datasets
- keep schema migrations explicit and testable
- avoid duplicate records when the latest value has not changed
- represent value validity ranges through first-seen and last-seen timestamps

The first implementation may start with SQLite if that reduces complexity, but the architecture must not prevent adding other database engines later.

The database schema should be generated and initialized automatically by the integration, similarly to how Home Assistant's native recorder manages its own storage setup.

## Recorder relationship

This integration is inspired by Home Assistant's standard recorder behavior, but it should not blindly clone its schema or internals.

The objective is to provide an alternative logging format better suited for:

- dataset generation
- feature extraction
- historical analysis
- ML training pipelines
- reproducible exports
- compact historical state representation

When possible, reuse Home Assistant event and state APIs rather than duplicating internal recorder behavior.

Do not depend on unsupported internal recorder implementation details unless there is a clear reason and the trade-off is documented.

The integration should be conceptually similar to the native recorder/logger role, but its storage model must be different and optimized for ML-oriented state and attribute history.

## Code quality rules

- Use Python type hints consistently.
- Use `from __future__ import annotations` where appropriate.
- Prefer `dataclasses` or typed structures for internal records.
- Keep functions small and testable.
- Separate Home Assistant integration glue from database and storage logic.
- Avoid global mutable state.
- Avoid broad `except Exception` unless the exception is logged and handled intentionally.
- Use structured logging.
- Do not use print statements.
- Do not introduce synchronous database calls inside async Home Assistant callbacks.
- If synchronous database drivers are used, isolate them through Home Assistant executor jobs or a dedicated safe abstraction.
- Keep domain constants in `const.py`.
- Keep storage-specific code isolated from Home Assistant setup code.
- Make failure modes explicit.

## Async and performance rules

The integration must not block the Home Assistant event loop.

For state and attribute logging:

- avoid slow operations inside callbacks
- buffer writes where appropriate
- use controlled batch flushing
- handle shutdown cleanly
- avoid unbounded memory growth
- apply backpressure or a documented dropping policy if needed
- document any data-loss trade-offs clearly

Database writes must be designed so that Home Assistant remains responsive even under high state-change volume.

## Testing expectations

Add or update tests whenever behavior changes.

Prioritize tests for:

- config flow happy path
- config flow invalid input
- duplicate configuration prevention
- setup and unload
- database schema initialization
- state serialization
- attribute serialization
- deduplication logic
- validity-range behavior
- migration behavior
- error handling
- listener registration and cleanup
- graceful shutdown behavior

Tests should be deterministic and must not require a real Home Assistant server, real database server, or real API tokens unless explicitly marked as integration or manual tests.

## Documentation expectations

Keep documentation clear, technical, and maintainable.

Documentation should eventually cover:

- project purpose
- installation instructions
- configuration instructions
- supported database backends
- known limitations
- development setup
- security notes
- roadmap
- database model
- deduplication behavior
- validity-range semantics

Documentation should be clear enough for Home Assistant users and precise enough for future maintainers.

Do not document unsupported features as if they already exist.

## Git workflow

Commit messages must follow Conventional Commits (see `CONTRIBUTING.md` for full reference and branch naming rules).

Before proposing a commit, summarize:

- what changed
- why it changed
- how it was tested

Never push directly to `main`. Work on a `feat/*`, `fix/*`, or equivalent branch and open a pull request against `main`; pull requests are squash merged.

## Development workflow

When asked to implement changes:

1. Inspect the existing repository structure first.
2. Propose a minimal plan.
3. Make focused changes.
4. Avoid unrelated rewrites.
5. Run relevant tests or explain why they could not be run.
6. Report modified files.
7. Highlight risks, assumptions, and follow-up work.

Do not create large architectural rewrites without an explicit reason.

Do not introduce features that were not requested unless they are necessary for the requested change.

Prefer small, reviewable commits.

## Dependency policy

Keep dependencies minimal.

Before adding a dependency, explain:

- why it is needed
- whether Home Assistant already provides an equivalent
- whether it is async-compatible
- whether it is suitable for future Home Assistant core inclusion
- whether it increases installation or maintenance risk

Avoid dependencies that would make official Home Assistant adoption harder.

## Compatibility

Prefer compatibility with current Home Assistant development standards.

Avoid deprecated Home Assistant APIs.

When uncertain, follow:

- official Home Assistant developer documentation
- existing Home Assistant core integrations
- current Home Assistant integration quality scale expectations

Do not optimize for HACS-specific behavior.

HACS may be useful for early distribution, but the integration should not depend on HACS features to work correctly.

## Project boundaries

This project is not intended to be:

- a generic ETL framework
- a cloud service
- a dashboarding system
- a full data warehouse
- a telemetry exporter that sends user data outside the local environment by default
- an external Home Assistant client
- a replacement for Home Assistant's core event bus
- a raw event archive

The default behavior must be local-first and privacy-respecting.

## Implementation status

### Completed

1. domain constants and manifest
2. config flow (UI-based, SQLite default)
3. setup and unload lifecycle
4. storage abstraction (`StorageBackend` ABC, `ObservationRecord` dataclass)
5. SQLite backend (`aiosqlite`, WAL, FK cascade, typed columns, UUIDv7 PKs)
6. schema initialization (auto on first load)
7. entity state and attribute observer (`EVENT_STATE_CHANGED` listener)
8. deduplication logic (validity-range semantics, 10 typed value columns)
9. buffered async queue with periodic flush
10. initial test suite (44 tests: config flow, serialization, storage, dedup)
11. batch DB transactions (single transaction per flush, not per operation)
12. `EVENT_HOMEASSISTANT_STOP` listener for graceful shutdown flush
13. entity and attribute filter config (include/exclude domain/entity_id/attribute)
14. flush interval and batch size configurable via config entry options
15. schema migration system (`schema_version` table)
16. `diagnostics.py` (coordinator state, queue depth, last flush)
17. `quality_scale.yaml` (Bronze/Silver/Gold; Gold items `exception-translations` and `strict-typing` marked done)
18. expanded test coverage (94 tests: factory error paths, backend edge cases, queue overflow, flush rollback, coordinator lifecycle)
19. documentation (README: diagnostics section, options filter table, deduplication semantics)
20. DuckDB backend (`duckdb`, sync API wrapped in executor, same schema and migration pattern)
21. MySQL backend (`aiomysql`, connection pool, `%s` placeholders, `INSERT IGNORE`)
22. PostgreSQL backend (`asyncpg`, connection pool, `$N` placeholders, `ON CONFLICT DO NOTHING`)
23. config flow refactored to 3-step: type selection → embedded path OR server connection params
24. `strings.json` / `translations/en.json` updated for new steps (`embedded`, `server`)
25. `manifest.json` updated with `duckdb`, `aiomysql`, `asyncpg` requirements

26. tests for new backends and updated config flow (110 tests total)
27. version bumped to 1.0.0
28. `import_from_recorder` HA service (`services.yaml`, `importer.py`, registered in `__init__.py`):
    7-day sliding window chunks; RLE-compresses consecutive equal values into validity intervals;
    idempotent and resumable via `has_observations_in_range` skip logic; attributes tracked
    per-field; `_fetch_states` overrideable for testing; 20 new tests (130 total)
29. comprehensive `MySQLBackend` test suite (47 tests: schema init/migrations, lifecycle,
    entity management, observation CRUD, transaction control, helper functions); fixed
    `manifest.json` to actually list `aiomysql`/`asyncpg` requirements so Home Assistant
    auto-installs them on integration setup
30. DuckDB backend temporarily disabled: its native worker threads crash the Python
    interpreter on shutdown under Python 3.14 (`Fatal Python error: gilstate_tss_set`,
    confirmed via CI job logs). `create_backend()` now raises a clear `ValueError` for
    `db_type: duckdb`, the config flow no longer offers it, and it is no longer installed
    in `manifest.json` or `requirements-test-optional.txt`. The `duckdb.py` backend module
    and its unit tests remain in the repository (gated by `skipif duckdb not installed`)
    for an easy re-enable once upstream ships a Python 3.14-compatible release.
31. importer reliability and observability hardening: fixed a logging bug where
    `ExternalRecorderImporter` log lines were always prefixed `import_from_recorder:`
    even when running `import_from_external_db` (now uses a per-class `_LOG_PREFIX`);
    added an INFO-level progress log every 25 entities processed within a single
    day-sized chunk so heavy-volume days show visible forward progress; failures while
    fetching a chunk or importing one entity are now logged with full context (chunk
    range, entity id) before re-raising, so the importer never dies silently; added
    10s connect / 300s per-query timeouts to the MySQL and PostgreSQL external readers
    (`aiomysql`/`asyncpg` have no timeout by default, so a dead connection or network
    blip previously hung the import task forever with no error and no visible query on
    either database engine); both import services now reject a second concurrent call
    with a clear `ServiceValidationError` instead of racing, using the existing
    `coordinator.is_importing` flag (the *Import in progress* sensor) as the lock, set
    synchronously before the background task is scheduled to close the race window
32. the two import services (`import_from_recorder`, `import_from_external_db`) now
    respect the integration's configured `exclude_domains`/`exclude_entities`/
    `exclude_attributes` (previously the importer was completely disconnected from
    that config and only honored an ad-hoc per-call `exclude_entities`).
    `RecorderCoordinator` exposes them via new `exclude_domains`/`exclude_entities`/
    `exclude_attributes` properties; `RecorderImporter`/`ExternalRecorderImporter`
    accept them as constructor arguments and union them with per-call exclusion
    lists rather than replacing them. When `entity_ids` is omitted, configured
    `exclude_domains`/`exclude_entities` apply to the resolved entity list exactly
    as they do for live acquisition; when `entity_ids` is passed explicitly, that
    scope is treated as deliberate and bypasses the configured domain/entity
    excludes (only a per-call `exclude_entities` can still trim it). A new
    `exclude_attributes` per-call service field was added, symmetric to
    `exclude_entities`, and always merges with the configured
    `exclude_attributes` regardless of `entity_ids`.

### Next

33. data retention policy
34. export tooling
35. re-enable DuckDB backend once upstream fixes Python 3.14 shutdown crash

### Permanent constraints

- do not add external Home Assistant WebSocket access
- do not persist raw Home Assistant events as the main dataset
- do not introduce cloud services
- do not require environment variables or secrets in production
- additional backends must go behind the existing `StorageBackend` abstraction

## Local-only notes

Personal working notes, local credentials, temporary prompts, experiments, and machine-specific paths must go into `CLAUDE.local.md`, not this file.

`CLAUDE.local.md` must not be committed.
