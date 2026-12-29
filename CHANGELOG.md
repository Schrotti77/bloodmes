# Changelog

## 0.8.0

- `blood_test` retry limit (`max_attempts`, default 3; optional, 1-100): consecutive failed runs are
  counted per project + test selection (targets, filter, exact, tags) in
  `<data_dir>/test_attempts.json` (fields: attempts, failing_test, last_error, updated).
  - The run that reaches the limit returns `stop: true`, `error: "retry_limit_reached"`,
    `failing_test`, `last_error`, `attempts`, `attempts_left` and a message telling Hermes to stop
    and show the user the failing test, its last error and the attempted count.
  - Further calls for that selection return `blocked: true`, `error: "retry_limit_reached"` and do
    not execute `blood test`.
  - A passing run resets the count; `reset_attempts: true` clears it before running; `/blood reset`
    (and `/blood reset all`) clear it from chat.
  - Setup errors never count: `blood_not_found`, timeout/OS errors, missing compiler, offline
    mirror, no tests matched (no parsed summary). `list_only` bypasses the counter.
- New helpers `extract_failures` (failing test + last error from text or `--json` report),
  `load_attempts`, `save_attempts`, `_test_selection`, `_retry_limit_message`; `parse_test_report`
  rows now carry `detail`.
- Tests 19/19: `test_retry_limit_reached`, `test_retry_resets_after_pass`, `test_retry_manual_reset`,
  `test_retry_setup_errors_not_counted`, plus a real-CLI failing-test block in the integration test
  (blocked call does not run after the test file is fixed; `reset_attempts` then passes).
- Bundled skill `skills/blood/SKILL.md` notes the retry limit and how to reset; README gained a
  "Retry limit on `blood_test`" section and `/blood reset` in the slash list.

## 0.7.0

- New `/blood` slash command (`@plugin.command("blood", argument_mode="text")`): works without the
  model even when tools are hidden. `/blood` or `/blood status` prints the toolchain report
  (version, clang, lld-link, Windows SDK, MSVC CRT); `/blood help` lists verbs; any other verb is
  passed to `blood` verbatim (`/blood test -k division`, `/blood check`, `/blood build hello.main -o
  hello.exe`, `/blood guide overview`, `/blood pkg why`, `/blood new "C:/x/y"`, `/blood
  update-check`). Runs in the nearest project (or the working directory), timeout = the plugin's
  `timeout_seconds` capped at 300 s; `/blood test` puts a parsed summary line on top.
- `blood_status` shares `_status_text` with the slash command.
- Tests 15/15: `test_slash_command` drives `/blood` through `TestHost.run_command` (help, status,
  live `test`, `test -k greets`, `check`, `guide overview`, a bad verb, `new "<path>"`); the manifest
  test asserts the `SlashCommand` extension is declared.

## 0.6.0

- New tool `blood_rewrite` (14 tools): `action` = `list` / `preview` / `apply`; `to_version`,
  `from_version`, `pass_name`, `rules`, `allow_dirty`, `dirs`. Preview is the default and edits
  nothing; `list` works everywhere, preview/apply are Linux/macOS only (blood's own rule).
- New tool `blood_cache`: `blood cache prune` with `dry_run`, `max_gb`, `json` (structured
  `report` with entries, freed/remaining bytes, cap; a text fallback parser is used without json).
- `blood_inspect`: `json` returns a trimmed `report` — map rows (`items`, `total`), show
  (`name`, `hash`, `text`), guide (`topic`, `text`).
- `blood_test`: `tag`, `skip_tag`, `trials`, `timeout`, `update`, `last`, `failed`, `guard`
  (`on` / `underflow`), `sanitizer` (`asan`/`tsan`/`ubsan`), `dev`.
- `blood_check`: `dead` (`--dead`) and `entry` (`--entry NAME`) for lint.
- `blood_build`: `pgo` (`off` / `generate[=DIR]` / `use=PATH`) and `rt_prefix`.
- `blood_run`: `dev` (`--dev`).
- `blood_profile`: `save`, `compare`, `against`, `fn`, `threads`, `prove`, `heap_live`,
  `no_checksum`, `allow_exit`, `bytes` (alias so it does not shadow `str.bytes`), `target`, `args`
  (after `--`, with `--json` placed before the separator).
- New helper `_parse_json_value` (object or array) and `parse_cache_prune`.
- README: full 14-tool table, Troubleshooting section, updated Verified / Layout.
- Tests stay 14/14: extra live cases (inspect map/show/guide json, cache prune dry-run json,
  rewrite list + missing selector + Windows refusal, lint --dead, run --dev, profile flags) and
  extended argv-shape assertions for every new flag.

## 0.5.0

- New tool `blood_profile` (12 tools): `blood profile [ENTRY] [TARGET...]` with `release`, `sample`,
  `lines`, `callers`, `alloc`, `limit`, `runs`, `warmup`, `json`; `json=true` returns a trimmed
  `report` (verdict, runs, findings, hot functions).
- `blood_test`: `fuzz` (`"50"` / `"2s"`), `seeds` (`"3"` / `"0:8"`), `replay`, `trace`, `fail_fast`
  (`-x`), `show_output`, `slowest`, `exact`, `json`. `fuzz`/`trace` switch the engine to `vm`
  automatically (an explicit `engine="native"` is refused with `bad_argument`); `json=true` returns
  a trimmed `report` (counts, per-test rows, refusals) and still fills `summary` from it.
- `blood_check`: `json=true` returns a trimmed `report` (lint counts + findings; check verdict +
  packages).
- `blood_build`: `opt` (0-3 / s / z), `lto` (off / thin / full), `sanitizer` (asan / tsan / ubsan),
  `symbols`, `emit_header`.
- `blood_bench`: `json=true` returns per-benchmark rows (median/p95 ns, allocs, peak RSS, checksum).
- `blood_status`: reports `windows_sdk` (newest installed SDK version) and `msvc_crt` (path of
  `vcruntime.lib` in the newest MSVC toolset) so a native link failure is diagnosed before a build.
- JSON report helpers `_parse_json_text`, `parse_test_report`, `parse_lint_report`,
  `parse_bench_report`, `parse_profile_report`. The `json` input is a pydantic field alias
  (`as_json` internally), so it does not shadow `BaseModel.json`.
- Tests 12 -> 14: parser unit tests, argv-shape tests for every new flag, and live integration runs
  of `bench --json`, `test --json`, `lint --json`, `profile --json` and `fuzz` on a property test.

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
