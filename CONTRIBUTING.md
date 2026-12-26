# Contributing

## Reporting issues

Use the [issue templates](https://github.com/Matzaptor/ha-recorder-ext/issues/new/choose). Report
vulnerabilities privately, as described in [SECURITY.md](SECURITY.md).
Everyone taking part follows the [Code of Conduct](CODE_OF_CONDUCT.md).

## Development setup

Python 3.14.2 or later is needed, as for Home Assistant itself.

```bash
git clone https://github.com/Matzaptor/ha-recorder-ext.git
cd ha-recorder-ext
python3.14 -m venv .venv
source .venv/bin/activate
pip install -r requirements-lint.txt
pip install -r requirements-test-optional.txt   # database drivers
```

## Checks

```bash
ruff check . && ruff format --check .
mypy custom_components/ha_recorder_ext
pytest tests/ -v
```

All of them must pass. Add or update tests whenever you change behavior. No test needs a running
Home Assistant instance.

### Checks in CI

| Check | What it verifies | Required to merge |
|---|---|---|
| `lint` | style and types | yes |
| `tests (stable)` | the Home Assistant in `requirements-test.txt` | yes |
| `tests (minimum)` | the oldest Home Assistant declared in `hacs.json` | yes |
| `backends (...)` | real database servers and coverage | yes |
| `hassfest`, `hacs` | integration metadata | yes |
| `tests (beta)` | the newest Home Assistant, betas included; also runs daily | no |
| CodeQL | security analysis | no |

A red `tests (beta)` does not block a merge or a release, but look into it before that version of
Home Assistant is published.

When you raise the minimum, change `hacs.json` and `requirements-test-minimum.txt` together.

### Database servers

The storage contract tests (`test_backend_contract.py`) run on SQLite by default. CI also runs
them on MariaDB, MySQL and PostgreSQL. To do the same, point these variables at disposable
databases on `127.0.0.1`: **their tables are dropped**.

```bash
export TEST_MYSQL_URL=mysql://root:test@127.0.0.1:3306/rx_test
export TEST_POSTGRESQL_URL=postgresql://postgres:test@127.0.0.1:5432/rx_test
```

CI also fails if total coverage drops below 85 %. With both databases available:

```bash
pytest tests/ --cov=custom_components.ha_recorder_ext --cov-report=term-missing
```

## Branches and commits

- `main` is the only long-lived branch. It is always releasable and protected.
- Work on a short-lived branch named `<type>/<short-description>`, for example `fix/restart-state`,
  and open a pull request against `main`.
- Types: `feat`, `fix`, `docs`, `refactor`, `perf`, `test`, `ci`, `chore`.
- Commits and pull request titles follow [Conventional Commits](https://www.conventionalcommits.org/):
  `<type>(<optional scope>): <description>`. Mark a breaking change with `!` or a
  `BREAKING CHANGE:` footer.
- Pull requests are squash merged, so the title becomes the commit on `main`. The branch is deleted
  after the merge.

## Scope and design

The long-term goal is an integration that Home Assistant could adopt, so nothing may depend on
HACS to work. New database backends go behind the `StorageBackend` abstraction.

Out of scope for now: cloud sync or remote export, dashboards or frontend components, and
archiving raw Home Assistant events (the data model is observation-based, not event-based).
If you are unsure, open an issue first.

Schema changes need an explicit migration and a test for it.

## Releases (maintainers)

Versions follow [Semantic Versioning](https://semver.org/). Published releases are immutable.

1. In a pull request, set `version` in `manifest.json` and move the `[Unreleased]` entries of
   `CHANGELOG.md` under the new version.
2. After the merge, wait for the **Tests** and **Validate** workflows to pass on `main`.
3. Save a **draft** GitHub release tagged `v<version>` that lists what changes for users. Do not
   publish it by hand.
4. Run the **Release** workflow on `main` with that tag: it attaches `ha_recorder_ext.zip`, publishes the
   release and announces it in Discussions.
