# Changelog

## 0.4.1

- `blood_pkg`: when Blood answers `Git mirror unavailable offline` (a machine that has never
  fetched its package mirror), the result carries a `hint`: rerun the same call with
  `offline=false` — `dry_run=true` is enough — to populate the mirror; offline works after that.
- `tests/test_blood.py`: `test_integration_project` no longer fails on a clean machine. The
  offline dry-run probe now detects that message, retries the dry-run without `offline`, and
  skips the probe with a note when even that has no network. New `test_pkg_mirror_offline_hint`
  covers the hint; 12/12.
- README: the suite also passes on Linux x86-64 once the package mirror is cached.

## 0.4.0

- Four new tools (7 -> 11):
  - `blood_pkg` — `blood pkg add|remove|update|lock|fetch|why|info` with `name`, `test`,
    `dep_name` (`--name`), `path`, `tag` / `branch` / `rev`, `caps`, `allow_ffi`,
    `allow_callbacks`, `dry_run`, `offline`. `name` is required for add/remove/why/info and is
    refused early with `missing_argument`.
  - `blood_bench` — `blood bench` with `targets`, `filter` (`-k`), `samples`, `warmup_ms`,
    `min_ms`, `hw`, `compare`, `save`; returns the table, and adds a `hint` when the project has
    no `bench_*` functions.
  - `blood_update_check` — `blood update --check`: returns `state` `current` | `update_available`
    | `error` (exit 0 / 1 / 2), `update_available`, `version` and `ok` (true for 0 and 1). Never
    downloads anything; default timeout 60 s.
  - `blood_toolchain` — `blood toolchain list|use|install|default`; `version` required for the
    three non-list actions; `use` resolves the project manifest it writes the pin into.
- Honest network note in the manifest, docstring and README: the plugin's own code makes no
  network calls, but `blood_pkg` (add/update/lock/fetch), `blood_update_check` and
  `blood_toolchain` (install/default) ask the blood binary to use the network — that is what
  those tools exist for; `offline=true` forbids it where blood supports it.
- `_timeout(args, ctx, default=...)` — a per-tool default timeout.
- Tests 8 -> 11: `parse_update_check`, argv-shape checks for the four new tools (stubbed
  `run_blood`), the update-check states, and live `pkg add --dry-run --offline`, `pkg why`,
  `toolchain list`, `bench` (empty project and a real `bench_*`) in the integration project.

## 0.3.0

- Add `docs/banner.jpg` (1200x600) and show it at the top of the README; the catalog entry pins it as
  its card image.

## 0.3.0

- Migrated to the Hermes Python SDK: `plugin = hermes_sdk.Plugin()`, seven `@plugin.tool`
  declarations with `ToolParams` inputs (pydantic field descriptions become the JSON schema), and
  `plugin.skill("blood", "skills/blood/SKILL.md")`. No legacy `register(ctx)` entry point.
- `requires_hermes` is now `>=1.1.0` (first release line that ships `hermes_sdk`).
- Tests use `hermes_sdk.testing.TestHost` + `FakeServices`; 8/8.
- Tool results are returned as dicts (JSON-compatible objects) instead of pre-serialized strings.

## 0.2.0

- `blood_status`: also searches the standard LLVM dirs (`C:\Program Files\LLVM\bin`) for `clang` and
  `lld-link`, so it reports them correctly when the host process PATH predates the toolchain install.
- `blood_test`: `list_only` no longer appends `--engine` (Blood rejects `--engine` together with
  `--list`).
- `blood_test`: `ok` now means "no failed tests and at least one test executed"; a run where some
  tests are refused by the engine returns `ok: true` plus a `hint` naming the engine to use
  (`vm` for property/`Tape` and `Deterministic` task tests, `native` for host-effect tests).
- Tests: `list_only`, clang/lld detection and the refusal-hint path covered; 7/7.

## 0.1.0

- Initial release: 7 tools (`blood_status`, `blood_new`, `blood_test`, `blood_check`, `blood_build`,
  `blood_run`, `blood_inspect`), bundled official Blood skill, settings `blood_path`,
  `default_engine`, `timeout_seconds`.
