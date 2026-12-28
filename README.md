![BLOODMES — Blood plugin for Hermes Agent](docs/banner.jpg)

# BLOODMES

A [Hermes Agent](https://github.com/NousResearch/hermes-agent) plugin that drives the
[Blood](https://github.com/anomalyco/blood) language compiler (`blood-lang.org`) from chat —
twelve typed tools declared with the Hermes Python SDK (`hermes_sdk`), argv-only execution,
no network calls of the plugin's own.

```bash
hermes plugins install YAN-XBT/bloodmes
hermes plugins enable bloodmes
```

## Tools

| Tool | What it does |
|---|---|
| `blood_status` | Finds the `blood` executable, reports its version, whether `clang` / `lld-link` are reachable, and (Windows) the Windows SDK version + MSVC `vcruntime.lib` |
| `blood_new` | `blood new <path>` — creates a project (`--name`, `--lib`, `--workspace`) |
| `blood_test` | `blood test` with parsed `picked / executed / passed / failed / skipped / refused` counts; `fuzz`, `seeds`, `replay`, `trace`, `fail_fast`, `show_output`, `slowest`, `exact`, `json` |
| `blood_check` | `blood check` or `blood lint` (optional `--fix`, `--dry-run`, `json`) |
| `blood_build` | `blood build [ENTRY] [-o OUT] [--emit exe\|dylib\|cdylib\|staticlib\|ir] [--opt 0-3\|s\|z] [--lto off\|thin\|full] [--asan/--tsan/--ubsan] [--symbols] [--emit-header PATH] [--target …]` |
| `blood_run` | `blood run [ENTRY] [-- ARGS…]` |
| `blood_inspect` | `blood show`, `blood map`, `blood guide` — signatures, docs, code maps, offline guides |
| `blood_profile` | `blood profile` — runtime/compiler diagnosis of an entry (`--release`, `--sample`, `--lines`, `--callers`, `--alloc`, `--limit`, `--runs`, `--json`) |
| `blood_pkg` | `blood pkg add\|remove\|update\|lock\|fetch\|why\|info` — dependencies (`--test`, `--caps`, `--allow-ffi`, `--dry-run`, `--offline`, Git `--tag/--branch/--rev`) |
| `blood_bench` | `blood bench` — run the project's `bench_*` functions (`-k`, `--samples`, `--min-ms`, `--save`, `--compare`, `json`) |
| `blood_update_check` | `blood update --check` — is a newer compiler out? (`state`: `current` \| `update_available` \| `error`; downloads nothing) |
| `blood_toolchain` | `blood toolchain list\|use\|install\|default` — list compilers or write the `toolchain:` pin into the project |

It also ships Blood's official agent skill (registered as `bloodmes:blood`).

## Why a plugin instead of just a skill

- **One round trip, typed arguments** — no shell quoting, no `export PATH=…` per call.
- **Finds the compiler** even when the host process PATH predates the install: PATH, then the
  standard install dirs, then (Windows) the user PATH from the registry.
- **Parsed results** — `blood_test` returns structured counts, plus a hint when a test is refused
  because of the engine (`seed`/`Tape` property tests and `Deterministic` task tests need
  `engine: "vm"`; host-effect tests such as `dbg`, `MemFs`, `Stdio` need `engine: "native"`).
- **Safe execution** — argv lists only (`shell=False`), per-call timeout, output clipping, runs in
  the resolved project directory (nearest `package.blood`/`workspace.blood`).
- **Network is opt-in by design** — the plugin's own code never opens a socket. `blood_pkg`
  (add / update / lock / fetch), `blood_update_check` and `blood_toolchain` (install / default)
  ask the `blood` binary to reach the network because that is what those tools exist for;
  `blood_pkg` takes `offline: true` / `dry_run: true` to forbid it, and every other tool is local.

## Settings (`plugins.entries.bloodmes.settings`)

| Key | Default | Meaning |
|---|---|---|
| `blood_path` | `""` | Explicit path to `blood` / `blood.exe`; empty = PATH, then standard install dirs |
| `default_engine` | `native` | `native` or `vm` |
| `timeout_seconds` | `300` | Per-command timeout (capped at 1800) |

```bash
hermes config set plugins.entries.bloodmes.settings.blood_path "C:/Users/me/AppData/Local/Programs/Blood/bin/blood.exe"
```

## Requirements

- Hermes Agent `>= 1.1.0` (the release that ships `hermes_sdk`).
- A local Blood installation (release `0.0.25` or newer):
  Windows → `tools/install/install.ps1`; macOS/Linux → `install.sh`.
- Native builds: Clang 16+ and (Windows) MSVC Build Tools + Windows SDK. `engine: "vm"` tests and
  `blood guide`/`blood show` work without a linker.

## Verified

Tested on Windows 11 x86-64 with Blood `0.0.25` and Hermes `v1.1.2`:

- `python tests/test_blood.py` (with Hermes Agent's Python, or `PYTHONPATH` pointing at the
  Hermes checkout) — 14/14. Uses the SDK's `TestHost` + `FakeServices` and the real `blood` CLI
  against a throwaway project: `new`, `test`, `test --list`, `check`, `lint`, `run`, `build`, a
  failing test reported as `failed=1`, `pkg add --dry-run --offline` (falls back to an online
  dry-run, or skips the probe, when the package mirror is not cached yet), `pkg why`,
  `toolchain list`, `bench` (empty project and a real `bench_*` function), plus unit tests for
  the argv each new tool builds, the `update --check` exit-code states, the mirror-offline hint,
  the `--json` report parsers, and invalid arguments refused before the tool runs. New in 0.5.0:
  live `bench --json`, `test --json`, `lint --json`, `profile --json`, and `fuzz` on a property test.
- `hermes plugins doctor <dir> --ci` — `registrations: 12 tool(s), 0 hook(s)`.
- `hermes plugins validate <dir> --require-sdk` — passed (SDK declarations match, security scan
  safe, declared tools match, no core overrides).
- Every tool exercised from a live session via `hermes chat -q`.

The suite also passes on Linux x86-64 (11/11 for the 0.4.0 set; the mirror-hint test added in
0.4.1 brings it to 12), once Blood's package mirror has been cached — the first `blood pkg add`
without `--offline` fetches it. On a clean machine the offline probe fails with `Git mirror
unavailable offline`; the test then retries the dry-run without `offline`, and skips the probe if
even that cannot reach the network.

Resolution there follows Blood's standard install locations (`~/.blood/bin/blood`,
`~/.local/blood/blood`, PATH). The suite has not been run on macOS yet.

## Tests

```bash
python tests/test_blood.py
```

Loads the package by path, imports `hermes_sdk` (from Hermes Agent's Python or the checkout next to
it), checks that `plugin.yaml` lists exactly the declarations the SDK `Plugin` exports, then drives
`plugin.tools` through `TestHost`/`FakeServices`. Tests that need the real compiler skip cleanly
when no `blood` is found; without `hermes_sdk` the suite prints SKIP and exits 0.

## What it touches

- Runs the local `blood` binary as a subprocess (argv list, `shell=False`) inside the project dir.
- Reads: the plugin's bundled skill files; on Windows the `HKCU\Environment\Path` value to locate a
  fresh install.
- Writes: nothing of its own beyond the user's own Blood commands (`blood new`, `blood build -o`,
  `blood lint --fix`, `blood pkg add/remove`, `blood toolchain use` write where Blood writes).
- Network: none in the plugin's own code. `blood_update_check` runs `blood update --check` (one
  request to the release endpoint, nothing downloaded); `blood_pkg` and `blood_toolchain` pass
  `--offline` / `offline: true` through to blood when you ask for it. No credentials, no telemetry.

## Layout

```
plugin.yaml        manifest (tools, settings)
docs/banner.jpg    1200x600 catalog banner
__init__.py        hermes_sdk.Plugin with eleven @plugin.tool declarations + plugin.skill("blood", ...)
skills/blood/      bundled official Blood skill (MIT, from anomalyco/blood)
tests/test_blood.py
```

## License

MIT — see [LICENSE](LICENSE). The bundled skill text belongs to the Blood project (MIT).
