# Changelog

## 0.3.1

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
