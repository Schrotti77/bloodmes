"""Blood — drive the Blood language toolchain (blood-lang.org) from Hermes Agent.

Seven tools over the local `blood` executable:

  blood_status    where blood is, its version, and whether Clang / lld-link are reachable
  blood_new       create a new Blood project (`blood new`)
  blood_test      run `blood test`, return parsed pass/fail counts
  blood_check     `blood check` or `blood lint` (with optional --fix)
  blood_build     `blood build` an entry to an executable (or other emit kind)
  blood_run       `blood run` an entry with arguments
  blood_inspect   `blood show`, `blood map` and `blood guide` (signatures, docs, guides)

Every command runs as an argv list (no shell) in the resolved project directory, with the blood
binary's own directory prepended to PATH so a freshly installed compiler works even when the host
process inherited an older PATH. The plugin itself makes no network calls.

Ships the official Blood skill (skills/blood/SKILL.md + references) registered as `blood:blood`.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

PLUGIN_NAME = "bloodmes"
TOOLSET = "blood"
SKILL = "blood"
SKILL_DESCRIPTION = "Write, test and ship Blood code, or work on the Blood compiler."

MAX_TIMEOUT = 1800
DEFAULT_TIMEOUT = 300
OUTPUT_LIMIT = 12000

# Keys read from plugins.entries.bloodmes.settings — read one key at a time (ctx.get_config(k, default)).
SETTING_KEYS = ("blood_path", "default_engine", "timeout_seconds")


# ---------------------------------------------------------------- helpers


def _ok(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False)


def _err(error: str, message: str, **extra: Any) -> str:
    payload: dict[str, Any] = {"ok": False, "error": error, "message": message}
    payload.update(extra)
    return json.dumps(payload, ensure_ascii=False)


def _clip(text: str, limit: int = OUTPUT_LIMIT) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    head = limit // 3
    tail = limit - head
    return text[:head] + "\n... [truncated] ...\n" + text[-tail:], True


def _candidate_paths() -> list[Path]:
    """Standard install locations for the blood executable."""
    out: list[Path] = []
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA")
        profile = os.environ.get("USERPROFILE")
        if local:
            out.append(Path(local) / "Programs" / "Blood" / "bin" / "blood.exe")
        if profile:
            out.append(Path(profile) / ".blood" / "bin" / "blood.exe")
            out.append(Path(profile) / ".local" / "blood" / "blood.exe")
        # The user PATH in the registry knows where a fresh installer put it, even when this
        # process' own PATH predates the install.
        try:
            import winreg  # type: ignore

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
                raw, _ = winreg.QueryValueEx(key, "Path")
            for part in str(raw).split(";"):
                part = os.path.expandvars(part.strip().strip('"'))
                if part:
                    out.append(Path(part) / "blood.exe")
        except Exception:
            pass
    else:
        out.append(Path.home() / ".blood" / "bin" / "blood")
        out.append(Path.home() / ".local" / "blood" / "blood")
    return out


def _which_tool(name: str) -> str | None:
    """shutil.which, then LLVM's and the Blood install's own bin dirs (a process PATH may predate them)."""
    found = shutil.which(name) or shutil.which(name + ".exe")
    if found:
        return found
    dirs: list[Path] = []
    if sys.platform == "win32":
        for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
            if base:
                dirs.append(Path(base) / "LLVM" / "bin")
    dirs += [p.parent for p in _candidate_paths()]
    for d in dirs:
        try:
            cand = d / name
            if cand.is_file():
                return str(cand)
            if sys.platform == "win32" and (d / (name + ".exe")).is_file():
                return str(d / (name + ".exe"))
        except OSError:
            continue
    return None


def find_blood(configured: str = "") -> str | None:
    """Resolve the blood executable: explicit setting, PATH, then standard install dirs."""
    configured = (configured or "").strip().strip('"')
    if configured:
        p = Path(os.path.expandvars(os.path.expanduser(configured)))
        if p.is_file():
            return str(p)
    found = shutil.which("blood")
    if found:
        return found
    for cand in _candidate_paths():
        try:
            if cand.is_file():
                return str(cand)
        except OSError:
            continue
    return None


def _env_with(path: str) -> dict[str, str]:
    env = dict(os.environ)
    bin_dir = str(Path(path).parent)
    current = env.get("PATH") or env.get("Path") or ""
    env["PATH"] = bin_dir + os.pathsep + current
    if sys.platform == "win32":
        env["Path"] = env["PATH"]
    return env


def _to_text(data: Any) -> str:
    if data is None:
        return ""
    if isinstance(data, bytes):
        return data.decode("utf-8", errors="replace")
    return str(data)


def run_blood(
    blood: str,
    args: list[str],
    cwd: Path | None,
    timeout: int,
) -> dict[str, Any]:
    """Run `blood <args>` and return the raw result; never raises."""
    argv = [blood, *args]
    try:
        proc = subprocess.run(
            argv,
            cwd=str(cwd) if cwd else None,
            env=_env_with(blood),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        return {
            "ok": True,
            "exit_code": proc.returncode,
            "stdout": proc.stdout or "",
            "stderr": proc.stderr or "",
            "timeout": False,
        }
    except subprocess.TimeoutExpired as exc:
        return {
            "ok": False,
            "error": "timeout",
            "exit_code": None,
            "stdout": _to_text(exc.stdout),
            "stderr": _to_text(exc.stderr),
            "timeout": True,
            "message": f"blood {' '.join(args[:2])} did not finish within {timeout}s",
        }
    except FileNotFoundError:
        return {
            "ok": False,
            "error": "blood_not_found",
            "exit_code": None,
            "stdout": "",
            "stderr": "",
            "timeout": False,
            "message": f"cannot execute {blood}",
        }
    except OSError as exc:
        return {
            "ok": False,
            "error": "os_error",
            "exit_code": None,
            "stdout": "",
            "stderr": "",
            "timeout": False,
            "message": str(exc),
        }


def _project_from(start: str | Path | None) -> Path | None:
    """Nearest directory at or above `start` holding a package.blood (or workspace.blood)."""
    if not start:
        return None
    p = Path(os.path.expandvars(os.path.expanduser(str(start))))
    try:
        p = p.resolve()
    except OSError:
        pass
    if p.is_file():
        p = p.parent
    for depth in range(0, 8):
        if (p / "package.blood").is_file() or (p / "workspace.blood").is_file():
            return p
        if p.parent == p:
            break
        p = p.parent
    return None


def _resolve_cwd(args: dict, require_project: bool = True) -> tuple[Path | None, str | None]:
    """Return (cwd, error_json). Explicit `project` wins; otherwise walk up from the host cwd."""
    explicit = args.get("project")
    if explicit:
        p = Path(os.path.expandvars(os.path.expanduser(str(explicit))))
        if not p.exists():
            return None, _err("project_not_found", f"no such path: {p}")
        if p.is_file():
            p = p.parent
        proj = _project_from(p)
        if proj is None:
            if require_project:
                return None, _err(
                    "no_manifest",
                    f"{p} has no package.blood or workspace.blood",
                )
            return p.resolve(), None
        return proj, None
    proj = _project_from(os.getcwd())
    if proj is None:
        if require_project:
            return None, _err(
                "no_project",
                "no Blood project here. Pass `project` (a directory containing package.blood) "
                "or create one with blood_new.",
            )
        return Path.cwd(), None
    return proj, None


def _timeout(args: dict, setting) -> int:
    raw = args.get("timeout_seconds")
    if raw is None:
        raw = setting("timeout_seconds") or DEFAULT_TIMEOUT
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = DEFAULT_TIMEOUT
    return max(1, min(value, MAX_TIMEOUT))


def _result(raw: dict[str, Any]) -> str:
    """Turn a run_blood() dict into the tool's JSON string."""
    if not raw.get("ok", False):
        out, _ = _clip(raw.get("stdout", ""))
        err, _ = _clip(raw.get("stderr", ""))
        return _err(
            raw.get("error") or "failed",
            raw.get("message", ""),
            stdout=out,
            stderr=err,
        )
    out, out_clipped = _clip(raw.get("stdout", ""))
    err, err_clipped = _clip(raw.get("stderr", ""))
    payload = {
        "ok": raw["exit_code"] == 0,
        "exit_code": raw["exit_code"],
        "stdout": out,
        "stderr": err,
    }
    if out_clipped or err_clipped:
        payload["truncated"] = True
    return json.dumps(payload, ensure_ascii=False)


_TEST_LINE = re.compile(r"(?:^|\b)listed=(\d+)\s+picked=(\d+)\s+executed=(\d+)\s+passed=(\d+)\s+failed=(\d+)\s+skipped=(\d+)\s+refused=(\d+)(.*)$")


def parse_test_summary(stdout: str, stderr: str) -> dict[str, Any] | None:
    """Parse the runner's trailing `ok listed=.. picked=.. ...` line, if present."""
    lines = [line.strip() for line in (stdout + "\n" + stderr).splitlines() if line.strip()]
    for line in reversed(lines):
        m = _TEST_LINE.search(line)
        if m:
            summary: dict[str, Any] = {
                "status": "ok" if line.startswith("ok") else "fail",
                "listed": int(m.group(1)),
                "picked": int(m.group(2)),
                "executed": int(m.group(3)),
                "passed": int(m.group(4)),
                "failed": int(m.group(5)),
                "skipped": int(m.group(6)),
                "refused": int(m.group(7)),
            }
            for key in ("cached", "replayed"):
                km = re.search(rf"\b{key}=(\d+)", m.group(8) or "")
                if km:
                    summary[key] = int(km.group(1))
            return summary
    return None


# ---------------------------------------------------------------- tools


def tool_status(args: dict, setting=None, **kw: Any) -> str:
    setting = setting or (lambda key, default=None: None)
    blood = find_blood(str(setting("blood_path", "") or ""))
    if not blood:
        return _err(
            "blood_not_found",
            "blood executable not found. Install it (Windows: tools/install/install.ps1; macOS/Linux: "
            "install.sh) or set plugins.entries.bloodmes.settings.blood_path.",
            searched=[str(p) for p in _candidate_paths()],
        )
    raw = run_blood(blood, ["--version"], None, 60)
    return _ok(
        {
            "ok": raw.get("ok", False),
            "blood": blood,
            "version": (raw.get("stdout") or raw.get("stderr") or "").strip(),
            "clang": _which_tool("clang"),
            "lld_link": _which_tool("lld-link"),
            "platform": sys.platform,
        }
    )


def tool_new(args: dict, setting=None, **kw: Any) -> str:
    setting = setting or (lambda key, default=None: None)
    blood = find_blood(str(setting("blood_path", "") or ""))
    if not blood:
        return _err("blood_not_found", "blood executable not found (run blood_status).")
    path = str(args.get("path") or "").strip()
    if not path:
        return _err("missing_argument", "`path` is required, e.g. \"~/projects/hello\" or \"hello\".")
    argv = ["new", path]
    name = str(args.get("name") or "").strip()
    if name:
        if args.get("lib"):
            argv.append("--lib")
        if args.get("workspace"):
            argv.append("--workspace")
        argv += ["--name", name]
    raw = run_blood(blood, argv, Path.cwd(), _timeout(args, setting))
    if not raw.get("ok", False):
        return _result(raw)
    target = Path(os.path.expandvars(os.path.expanduser(path)))
    files: list[str] = []
    if target.is_dir():
        files = sorted(p.name for p in target.iterdir())
    out, _ = _clip(raw.get("stdout", ""))
    return _ok(
        {
            "ok": raw["exit_code"] == 0,
            "exit_code": raw["exit_code"],
            "path": str(target),
            "files": files,
            "stdout": out,
        }
    )


def tool_test(args: dict, setting=None, **kw: Any) -> str:
    setting = setting or (lambda key, default=None: None)
    blood = find_blood(str(setting("blood_path", "") or ""))
    if not blood:
        return _err("blood_not_found", "blood executable not found (run blood_status).")
    cwd, error = _resolve_cwd(args)
    if error:
        return error
    argv = ["test"]
    targets = args.get("targets") or []
    if isinstance(targets, str):
        targets = [targets]
    for t in targets:
        if str(t).strip():
            argv.append(str(t))
    if args.get("filter"):
        argv += ["-k", str(args["filter"])]
    engine = args.get("engine") or setting("default_engine", "native") or "native"
    if engine not in ("native", "vm"):
        return _err("bad_argument", "engine must be native or vm")
    if args.get("list_only"):
        # `--engine` cannot be combined with `--list`.
        argv.append("--list")
    else:
        argv += ["--engine", str(engine)]
    if args.get("seed") is not None:
        argv += ["--seed", str(int(args["seed"]))]
    if args.get("release"):
        argv.append("--release")
    if args.get("all_reaching"):
        argv.append("--all-reaching")
    raw = run_blood(blood, argv, cwd, _timeout(args, setting))
    if not raw.get("ok", False):
        return _result(raw)
    out, out_clipped = _clip(raw.get("stdout", ""))
    err, err_clipped = _clip(raw.get("stderr", ""))
    summary = parse_test_summary(raw.get("stdout", ""), raw.get("stderr", ""))
    passed = False
    if summary is not None:
        passed = summary["failed"] == 0 and summary["picked"] > 0 and summary["refused"] < summary["picked"]
    else:
        passed = raw["exit_code"] == 0
    payload: dict[str, Any] = {
        "ok": passed,
        "exit_code": raw["exit_code"],
        "project": str(cwd),
        "summary": summary,
        "stdout": out,
        "stderr": err,
    }
    if summary is not None and summary["refused"] > 0:
        payload["hint"] = (
            f"{summary['refused']} test(s) refused by this engine: property tests (seed/Tape) and "
            "Deterministic task tests need engine=vm; host-effect tests (dbg, Fs/MemFs, Stdio) need engine=native."
        )
    if raw["exit_code"] == 2 and summary is not None and summary["picked"] == 0:
        payload["hint"] = "exit 2: blood test matched no tests (check the target names or -k filter)."
    if out_clipped or err_clipped:
        payload["truncated"] = True
    return json.dumps(payload, ensure_ascii=False)


def tool_check(args: dict, setting=None, **kw: Any) -> str:
    setting = setting or (lambda key, default=None: None)
    blood = find_blood(str(setting("blood_path", "") or ""))
    if not blood:
        return _err("blood_not_found", "blood executable not found (run blood_status).")
    mode = str(args.get("mode") or "check")
    if mode not in ("check", "lint"):
        return _err("bad_argument", "mode must be check or lint")
    cwd, error = _resolve_cwd(args)
    if error:
        return error
    argv = [mode]
    targets = args.get("targets") or []
    if isinstance(targets, str):
        targets = [targets]
    for t in targets:
        if str(t).strip():
            argv.append(str(t))
    if mode == "lint" and args.get("fix"):
        argv.append("--fix")
        if args.get("dry_run"):
            argv.append("--dry-run")
    raw = run_blood(blood, argv, cwd, _timeout(args, setting))
    if not raw.get("ok", False):
        return _result(raw)
    out, out_clipped = _clip(raw.get("stdout", ""))
    err, err_clipped = _clip(raw.get("stderr", ""))
    payload: dict[str, Any] = {
        "ok": raw["exit_code"] == 0,
        "exit_code": raw["exit_code"],
        "mode": mode,
        "project": str(cwd),
        "stdout": out,
        "stderr": err,
    }
    if out_clipped or err_clipped:
        payload["truncated"] = True
    return json.dumps(payload, ensure_ascii=False)


def tool_build(args: dict, setting=None, **kw: Any) -> str:
    setting = setting or (lambda key, default=None: None)
    blood = find_blood(str(setting("blood_path", "") or ""))
    if not blood:
        return _err("blood_not_found", "blood executable not found (run blood_status).")
    cwd, error = _resolve_cwd(args)
    if error:
        return error
    argv = ["build"]
    if args.get("entry"):
        argv.append(str(args["entry"]))
    if args.get("out"):
        argv += ["-o", str(args["out"])]
    emit = args.get("emit")
    if emit:
        if emit not in ("exe", "dylib", "cdylib", "staticlib", "ir"):
            return _err("bad_argument", "emit must be exe, dylib, cdylib, staticlib or ir")
        argv += ["--emit", str(emit)]
    if args.get("target"):
        argv += ["--target", str(args["target"])]
    if args.get("dev"):
        argv.append("--dev")
    if args.get("release"):
        argv.append("--release")
    raw = run_blood(blood, argv, cwd, _timeout(args, setting))
    if not raw.get("ok", False):
        return _result(raw)
    out, out_clipped = _clip(raw.get("stdout", ""))
    err, err_clipped = _clip(raw.get("stderr", ""))
    payload: dict[str, Any] = {
        "ok": raw["exit_code"] == 0,
        "exit_code": raw["exit_code"],
        "project": str(cwd),
        "stdout": out,
        "stderr": err,
    }
    if args.get("out"):
        candidate = Path(os.path.expandvars(os.path.expanduser(str(args["out"]))))
        if not candidate.is_absolute():
            candidate = cwd / candidate
        payload["artifact"] = str(candidate)
        payload["artifact_exists"] = candidate.is_file()
    if out_clipped or err_clipped:
        payload["truncated"] = True
    return json.dumps(payload, ensure_ascii=False)


def tool_run(args: dict, setting=None, **kw: Any) -> str:
    setting = setting or (lambda key, default=None: None)
    blood = find_blood(str(setting("blood_path", "") or ""))
    if not blood:
        return _err("blood_not_found", "blood executable not found (run blood_status).")
    cwd, error = _resolve_cwd(args)
    if error:
        return error
    argv = ["run"]
    if args.get("entry"):
        argv.insert(1, str(args["entry"]))
    if args.get("release"):
        argv.append("--release")
    if args.get("symbols"):
        argv.append("--symbols")
    if args.get("target"):
        argv += ["--target", str(args["target"])]
    run_args = args.get("args") or []
    if isinstance(run_args, str):
        run_args = run_args.split()
    if run_args:
        argv.append("--")
        argv += [str(a) for a in run_args]
    raw = run_blood(blood, argv, cwd, _timeout(args, setting))
    if not raw.get("ok", False):
        return _result(raw)
    out, out_clipped = _clip(raw.get("stdout", ""))
    err, err_clipped = _clip(raw.get("stderr", ""))
    payload: dict[str, Any] = {
        "ok": raw["exit_code"] == 0,
        "exit_code": raw["exit_code"],
        "project": str(cwd),
        "stdout": out,
        "stderr": err,
    }
    if out_clipped or err_clipped:
        payload["truncated"] = True
    return json.dumps(payload, ensure_ascii=False)


def tool_inspect(args: dict, setting=None, **kw: Any) -> str:
    """blood show / blood map / blood guide — reading signatures, docs, structure, guides."""
    setting = setting or (lambda key, default=None: None)
    blood = find_blood(str(setting("blood_path", "") or ""))
    if not blood:
        return _err("blood_not_found", "blood executable not found (run blood_status).")
    action = str(args.get("action") or "guide")
    if action == "guide":
        topic = str(args.get("topic") or "list")
        argv = ["guide", topic]
        # Guides are offline and project-independent.
        raw = run_blood(blood, argv, Path.cwd(), _timeout(args, setting))
        if not raw.get("ok", False):
            return _result(raw)
        out, out_clipped = _clip(raw.get("stdout", ""), 16000)
        return _ok(
            {
                "ok": raw["exit_code"] == 0,
                "exit_code": raw["exit_code"],
                "topic": topic,
                "stdout": out,
                "truncated": out_clipped,
            }
        )
    if action not in ("show", "map"):
        return _err("bad_argument", "action must be show, map or guide")
    cwd, error = _resolve_cwd(args)
    if error:
        return error
    argv = [action]
    query = args.get("query") or args.get("symbol") or args.get("path") or ""
    if isinstance(query, list):
        argv += [str(q) for q in query if str(q).strip()]
    elif str(query).strip():
        argv.append(str(query))
    if action == "show":
        for flag in ("docs", "sig", "callers", "expanded"):
            if args.get(flag):
                argv.append("--" + flag)
    else:  # map
        for flag in ("sig", "docs", "all", "deps", "outline"):
            if args.get(flag):
                argv.append("--" + flag)
        if args.get("kind"):
            argv += ["--kind", str(args["kind"])]
    raw = run_blood(blood, argv, cwd, _timeout(args, setting))
    if not raw.get("ok", False):
        return _result(raw)
    out, out_clipped = _clip(raw.get("stdout", ""), 16000)
    err, err_clipped = _clip(raw.get("stderr", ""))
    payload: dict[str, Any] = {
        "ok": raw["exit_code"] == 0,
        "exit_code": raw["exit_code"],
        "action": action,
        "stdout": out,
        "stderr": err,
    }
    if out_clipped or err_clipped:
        payload["truncated"] = True
    return json.dumps(payload, ensure_ascii=False)


# ---------------------------------------------------------------- schemas

_PROJECT_PROP = {
    "type": "string",
    "description": "Directory holding package.blood (or workspace.blood). Defaults to the nearest project at/above the working directory.",
}

_SCHEMAS: dict[str, dict[str, Any]] = {
    "blood_status": {
        "name": "blood_status",
        "description": (
            "Check the Blood toolchain: where the blood executable is, its version, and whether clang "
            "and lld-link are reachable for native builds. Run this first when a Blood command fails to start."
        ),
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
    "blood_new": {
        "name": "blood_new",
        "description": "Create a new Blood project with `blood new <path>` (package.blood, main.blood, AGENTS.md).",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Directory to create, e.g. hello or C:/work/hello."},
                "name": {"type": "string", "description": "Optional package name (--name)."},
                "lib": {"type": "boolean", "description": "Create a library package (--lib)."},
                "workspace": {"type": "boolean", "description": "Create a workspace (--workspace)."},
                "timeout_seconds": {"type": "integer"},
            },
            "required": ["path"],
        },
    },
    "blood_test": {
        "name": "blood_test",
        "description": (
            "Run `blood test` in a Blood project. Returns the parsed summary counts (picked, executed, "
            "passed, failed, skipped, refused) plus output. Blood tests skipped/cached results are reported; "
            "exit code 2 means the selection matched no tests."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "project": _PROJECT_PROP,
                "targets": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Test names, files or paths to run, e.g. [\"hello.greets\"] or [\"main.blood\"]. Empty runs the project's selected tests.",
                },
                "filter": {"type": "string", "description": "Substring filter on test names (-k)."},
                "engine": {"type": "string", "enum": ["native", "vm"], "description": "native compiles and runs real code; vm needs no Clang."},
                "seed": {"type": "integer", "description": "Seed for property-based tests (--seed)."},
                "release": {"type": "boolean", "description": "Optimized build (--release)."},
                "list_only": {"type": "boolean", "description": "List matching tests without running them (--list)."},
                "all_reaching": {"type": "boolean", "description": "Allow wid selections over 500 tests (--all-reaching)."},
                "timeout_seconds": {"type": "integer"},
            },
            "required": [],
        },
    },
    "blood_check": {
        "name": "blood_check",
        "description": "Run `blood check` (type/ownership/service checks) or `blood lint` (with optional --fix) in a Blood project.",
        "parameters": {
            "type": "object",
            "properties": {
                "project": _PROJECT_PROP,
                "mode": {"type": "string", "enum": ["check", "lint"], "description": "Default check."},
                "targets": {"type": "array", "items": {"type": "string"}, "description": "Optional paths or symbols to check."},
                "fix": {"type": "boolean", "description": "lint only: apply fixes (--fix)."},
                "dry_run": {"type": "boolean", "description": "lint --fix only: show what would change (--dry-run)."},
                "timeout_seconds": {"type": "integer"},
            },
            "required": [],
        },
    },
    "blood_build": {
        "name": "blood_build",
        "description": "Build a Blood program with `blood build [ENTRY] [-o OUT] [--emit KIND] [--target TRIPLE]`.",
        "parameters": {
            "type": "object",
            "properties": {
                "project": _PROJECT_PROP,
                "entry": {"type": "string", "description": "Entry symbol such as hello.main. Defaults to the manifest's entry."},
                "out": {"type": "string", "description": "Output path (-o), relative to the project."},
                "emit": {"type": "string", "enum": ["exe", "dylib", "cdylib", "staticlib", "ir"]},
                "target": {"type": "string", "description": "Target triple, e.g. wasm32-wasip1 or x86_64-pc-windows-msvc."},
                "dev": {"type": "boolean", "description": "Unoptimized build (--dev)."},
                "release": {"type": "boolean", "description": "Optimized release build (--release)."},
                "timeout_seconds": {"type": "integer"},
            },
            "required": [],
        },
    },
    "blood_run": {
        "name": "blood_run",
        "description": "Run a Blood program with `blood run [ENTRY] [-- ARGS...]` and return its stdout/stderr and exit code.",
        "parameters": {
            "type": "object",
            "properties": {
                "project": _PROJECT_PROP,
                "entry": {"type": "string", "description": "Entry symbol such as hello.main. Defaults to the manifest's entry."},
                "args": {"type": "array", "items": {"type": "string"}, "description": "Arguments passed to the program after --."},
                "release": {"type": "boolean", "description": "Optimized build (--release)."},
                "symbols": {"type": "boolean", "description": "Include symbols (--symbols)."},
                "target": {"type": "string", "description": "Target triple (--target)."},
                "timeout_seconds": {"type": "integer"},
            },
            "required": [],
        },
    },
    "blood_inspect": {
        "name": "blood_inspect",
        "description": (
            "Read Blood's own documentation and code map: action=show (one definition, with --docs), "
            "action=map (signatures and structure of paths/globs), action=guide (offline topic guide: "
            "overview, std, language, ownership, effects, bytes, packages, concurrency, testing, ui, perf, "
            "ffi, style, naming, traps, upgrading, or 'list')."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["show", "map", "guide"], "description": "Default guide."},
                "topic": {"type": "string", "description": "guide: topic name or 'list'."},
                "query": {"type": "string", "description": "show: symbol(s); map: path or glob (e.g. std.text or csv.*)."},
                "docs": {"type": "boolean", "description": "Include docs."},
                "sig": {"type": "boolean", "description": "Signatures only."},
                "callers": {"type": "boolean", "description": "show: find callers."},
                "expanded": {"type": "boolean", "description": "show: expand definitions."},
                "outline": {"type": "boolean", "description": "map: outline view."},
                "all": {"type": "boolean", "description": "map: include private items."},
                "deps": {"type": "boolean", "description": "map: include dependencies."},
                "kind": {"type": "string", "description": "map: restrict to fn, type, trait, impl or test."},
                "project": _PROJECT_PROP,
                "timeout_seconds": {"type": "integer"},
            },
            "required": [],
        },
    },
}

_HANDLERS = {
    "blood_status": tool_status,
    "blood_new": tool_new,
    "blood_test": tool_test,
    "blood_check": tool_check,
    "blood_build": tool_build,
    "blood_run": tool_run,
    "blood_inspect": tool_inspect,
}


def register(ctx) -> None:
    def setting(key: str, default=None):
        try:
            return ctx.get_config(key, default)
        except TypeError:
            return ctx.get_config(key)
        except Exception:
            return default

    for name, schema in _SCHEMAS.items():
        handler = _HANDLERS[name]
        ctx.register_tool(
            name=name,
            toolset=TOOLSET,
            schema=schema,
            handler=(lambda args, _h=handler, _s=setting, **kw: _h(args, setting=_s, **kw)),
            emoji="🩸",
            description=schema["description"],
        )

    skill_path = Path(__file__).resolve().parent / "skills" / SKILL / "SKILL.md"
    if skill_path.is_file():
        try:
            ctx.register_skill(name=SKILL, path=skill_path, description=SKILL_DESCRIPTION)
        except Exception:
            pass


__all__ = ["register", "PLUGIN_NAME", "TOOLSET"]
