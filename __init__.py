"""BLOODMES — drive the Blood language toolchain (blood-lang.org) from Hermes Agent.

Seven tools over the local `blood` executable, declared with the Hermes Python SDK:

  blood_status    where blood is, its version, and whether Clang / lld-link are reachable
  blood_new       create a new Blood project (`blood new`)
  blood_test      run `blood test`, return parsed pass/fail counts
  blood_check     `blood check` or `blood lint` (with optional --fix)
  blood_build     `blood build` an entry to an executable (or another emit kind)
  blood_run       `blood run` an entry with arguments
  blood_inspect   `blood show`, `blood map` and `blood guide` (signatures, docs, guides)

Every command runs as an argv list (no shell) in the resolved project directory, with the blood
binary's own directory prepended to PATH so a freshly installed compiler works even when the host
process inherited an older PATH. The plugin itself makes no network calls.

Ships the official Blood skill (skills/blood/SKILL.md + references) as `bloodmes:blood`.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Literal, Optional

from pydantic import Field

from hermes_sdk import Plugin, ToolCall, ToolParams

PLUGIN_NAME = "bloodmes"
TOOLSET = "blood"

plugin = Plugin()
plugin.skill("blood", "skills/blood/SKILL.md", "Write, test and ship Blood code, or work on the Blood compiler.")

MAX_TIMEOUT = 1800
DEFAULT_TIMEOUT = 300
OUTPUT_LIMIT = 12000


# ---------------------------------------------------------------- helpers


def _setting(ctx: ToolCall, key: str, default: Any = None) -> Any:
    """One key of plugins.entries.bloodmes.settings (never the whole dict)."""
    try:
        value = ctx.services.settings.get(key, default)
    except Exception:
        return default
    return default if value is None else value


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
    for _ in range(0, 8):
        if (p / "package.blood").is_file() or (p / "workspace.blood").is_file():
            return p
        if p.parent == p:
            break
        p = p.parent
    return None


def _err(error: str, message: str, **extra: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {"ok": False, "error": error, "message": message}
    payload.update(extra)
    return payload


def _resolve_cwd(args: dict[str, Any], require_project: bool = True) -> tuple[Path | None, dict[str, Any] | None]:
    """Return (cwd, error_payload). Explicit `project` wins; otherwise walk up from the host cwd."""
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
                return None, _err("no_manifest", f"{p} has no package.blood or workspace.blood")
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


def _timeout(args: dict[str, Any], ctx: ToolCall) -> int:
    raw = args.get("timeout_seconds")
    if raw is None:
        raw = _setting(ctx, "timeout_seconds", DEFAULT_TIMEOUT)
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = DEFAULT_TIMEOUT
    return max(1, min(value, MAX_TIMEOUT))


def _failure(raw: dict[str, Any]) -> dict[str, Any]:
    """Turn a failed run_blood() dict into the tool's error payload."""
    out, _ = _clip(raw.get("stdout", ""))
    err, _ = _clip(raw.get("stderr", ""))
    return _err(raw.get("error") or "failed", raw.get("message", ""), stdout=out, stderr=err)


_TEST_LINE = re.compile(
    r"(?:^|\b)listed=(\d+)\s+picked=(\d+)\s+executed=(\d+)\s+passed=(\d+)\s+failed=(\d+)\s+skipped=(\d+)\s+refused=(\d+)(.*)$"
)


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


def _blood_for(ctx: ToolCall) -> tuple[str | None, dict[str, Any] | None]:
    blood = find_blood(str(_setting(ctx, "blood_path", "") or ""))
    if not blood:
        return None, _err(
            "blood_not_found",
            "blood executable not found. Install it (Windows: tools/install/install.ps1; macOS/Linux: "
            "install.sh) or set plugins.entries.bloodmes.settings.blood_path. "
            f"Searched: {', '.join(str(p) for p in _candidate_paths())}",
        )
    return blood, None


# ---------------------------------------------------------------- inputs


class BloodNewInputs(ToolParams):
    path: str = Field(description="Directory to create, e.g. hello or C:/work/hello.")
    name: str = Field(default="", description="Optional package name (--name).")
    lib: bool = Field(default=False, description="Create a library package (--lib).")
    workspace: bool = Field(default=False, description="Create a workspace (--workspace).")
    timeout_seconds: Optional[int] = Field(default=None, description="Override the plugin timeout (seconds).")


class BloodTestInputs(ToolParams):
    project: Optional[str] = Field(
        default=None,
        description="Directory holding package.blood (or workspace.blood). Defaults to the nearest project at/above the working directory.",
    )
    targets: list[str] = Field(
        default_factory=list,
        description='Test names, files or paths to run, e.g. ["hello.greets"] or ["main.blood"]. Empty runs the project\'s selected tests.',
    )
    filter: str = Field(default="", description="Substring filter on test names (-k).")
    engine: Optional[Literal["native", "vm"]] = Field(
        default=None,
        description="native compiles and runs real code; vm needs no Clang (property/Tape and Deterministic task tests need vm).",
    )
    seed: Optional[int] = Field(default=None, description="Seed for property-based tests (--seed).")
    release: bool = Field(default=False, description="Optimized build (--release).")
    list_only: bool = Field(default=False, description="List matching tests without running them (--list).")
    all_reaching: bool = Field(default=False, description="Allow wide selections over 500 tests (--all-reaching).")
    timeout_seconds: Optional[int] = Field(default=None, description="Override the plugin timeout (seconds).")


class BloodCheckInputs(ToolParams):
    project: Optional[str] = Field(default=None, description="Directory holding package.blood. Defaults to the nearest project at/above the working directory.")
    mode: Literal["check", "lint"] = Field(default="check", description="check: type/ownership/service checks; lint: style and correctness findings.")
    targets: list[str] = Field(default_factory=list, description="Optional paths or symbols to check.")
    fix: bool = Field(default=False, description="lint only: apply fixes (--fix).")
    dry_run: bool = Field(default=False, description="lint --fix only: show what would change (--dry-run).")
    timeout_seconds: Optional[int] = Field(default=None, description="Override the plugin timeout (seconds).")


class BloodBuildInputs(ToolParams):
    project: Optional[str] = Field(default=None, description="Directory holding package.blood. Defaults to the nearest project at/above the working directory.")
    entry: str = Field(default="", description="Entry symbol such as hello.main. Defaults to the manifest's entry.")
    out: str = Field(default="", description="Output path (-o), relative to the project.")
    emit: Optional[Literal["exe", "dylib", "cdylib", "staticlib", "ir"]] = Field(default=None, description="What to emit (--emit).")
    target: str = Field(default="", description="Target triple, e.g. wasm32-wasip1 or x86_64-pc-windows-msvc.")
    dev: bool = Field(default=False, description="Unoptimized build (--dev).")
    release: bool = Field(default=False, description="Optimized release build (--release).")
    timeout_seconds: Optional[int] = Field(default=None, description="Override the plugin timeout (seconds).")


class BloodRunInputs(ToolParams):
    project: Optional[str] = Field(default=None, description="Directory holding package.blood. Defaults to the nearest project at/above the working directory.")
    entry: str = Field(default="", description="Entry symbol such as hello.main. Defaults to the manifest's entry.")
    args: list[str] = Field(default_factory=list, description="Arguments passed to the program after --.")
    release: bool = Field(default=False, description="Optimized build (--release).")
    symbols: bool = Field(default=False, description="Include symbols (--symbols).")
    target: str = Field(default="", description="Target triple (--target).")
    timeout_seconds: Optional[int] = Field(default=None, description="Override the plugin timeout (seconds).")


class BloodInspectInputs(ToolParams):
    action: Literal["show", "map", "guide"] = Field(
        default="guide",
        description="show: one definition; map: signatures and structure of paths/globs; guide: offline topic guide.",
    )
    topic: str = Field(default="list", description="guide: topic name or 'list' (overview, std, language, ownership, effects, bytes, packages, concurrency, testing, ui, perf, ffi, style, naming, traps, upgrading).")
    query: str = Field(default="", description="show: symbol(s); map: path or glob (e.g. std.text or csv.*).")
    docs: bool = Field(default=False, description="Include docs.")
    sig: bool = Field(default=False, description="Signatures only.")
    callers: bool = Field(default=False, description="show: find callers.")
    expanded: bool = Field(default=False, description="show: expand definitions.")
    outline: bool = Field(default=False, description="map: outline view.")
    all: bool = Field(default=False, description="map: include private items.")
    deps: bool = Field(default=False, description="map: include dependencies.")
    kind: str = Field(default="", description="map: restrict to fn, type, trait, impl or test.")
    project: Optional[str] = Field(default=None, description="Directory holding package.blood (show/map). Defaults to the nearest project at/above the working directory.")
    timeout_seconds: Optional[int] = Field(default=None, description="Override the plugin timeout (seconds).")


# ---------------------------------------------------------------- tools


@plugin.tool(toolset=TOOLSET, emoji="🩸", summary="Check the Blood toolchain")
def blood_status(ctx: ToolCall) -> dict[str, Any]:
    """Check the Blood toolchain: where the blood executable is, its version, and whether clang
    and lld-link are reachable for native builds. Run this first when a Blood command fails to start."""
    blood, error = _blood_for(ctx)
    if error:
        return error
    raw = run_blood(blood, ["--version"], None, 60)
    return {
        "ok": raw.get("ok", False),
        "blood": blood,
        "version": (raw.get("stdout") or raw.get("stderr") or "").strip(),
        "clang": _which_tool("clang"),
        "lld_link": _which_tool("lld-link"),
        "platform": sys.platform,
    }


@plugin.tool(toolset=TOOLSET, emoji="🩸", summary="Create a Blood project")
def blood_new(ctx: ToolCall, inputs: BloodNewInputs) -> dict[str, Any]:
    """Create a new Blood project with `blood new <path>` (package.blood, main.blood, AGENTS.md)."""
    blood, error = _blood_for(ctx)
    if error:
        return error
    args = inputs.model_dump()
    path = args["path"].strip()
    argv = ["new", path]
    if args["name"].strip():
        if args["lib"]:
            argv.append("--lib")
        if args["workspace"]:
            argv.append("--workspace")
        argv += ["--name", args["name"].strip()]
    raw = run_blood(blood, argv, Path.cwd(), _timeout(args, ctx))
    if not raw.get("ok", False):
        return _failure(raw)
    target = Path(os.path.expandvars(os.path.expanduser(path)))
    files = sorted(p.name for p in target.iterdir()) if target.is_dir() else []
    out, _ = _clip(raw.get("stdout", ""))
    return {
        "ok": raw["exit_code"] == 0,
        "exit_code": raw["exit_code"],
        "path": str(target),
        "files": files,
        "stdout": out,
    }


@plugin.tool(toolset=TOOLSET, emoji="🩸", summary="Run blood test")
def blood_test(ctx: ToolCall, inputs: BloodTestInputs) -> dict[str, Any]:
    """Run `blood test` in a Blood project. Returns the parsed summary counts (picked, executed,
    passed, failed, skipped, refused) plus output. A run where some tests are refused by the engine
    still reports ok when nothing failed, with a hint naming the engine to use."""
    blood, error = _blood_for(ctx)
    if error:
        return error
    args = inputs.model_dump()
    cwd, error = _resolve_cwd(args)
    if error:
        return error
    argv = ["test"]
    for t in args["targets"]:
        if str(t).strip():
            argv.append(str(t))
    if args["filter"]:
        argv += ["-k", str(args["filter"])]
    engine = args.get("engine") or _setting(ctx, "default_engine", "native") or "native"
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
    raw = run_blood(blood, argv, cwd, _timeout(args, ctx))
    if not raw.get("ok", False):
        return _failure(raw)
    out, out_clipped = _clip(raw.get("stdout", ""))
    err, err_clipped = _clip(raw.get("stderr", ""))
    summary = parse_test_summary(raw.get("stdout", ""), raw.get("stderr", ""))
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
    return payload


@plugin.tool(toolset=TOOLSET, emoji="🩸", summary="Run blood check or blood lint")
def blood_check(ctx: ToolCall, inputs: BloodCheckInputs) -> dict[str, Any]:
    """Run `blood check` (type/ownership/service checks) or `blood lint` (with optional --fix) in a Blood project."""
    blood, error = _blood_for(ctx)
    if error:
        return error
    args = inputs.model_dump()
    cwd, error = _resolve_cwd(args)
    if error:
        return error
    mode = args["mode"]
    argv = [mode]
    for t in args["targets"]:
        if str(t).strip():
            argv.append(str(t))
    if mode == "lint" and args.get("fix"):
        argv.append("--fix")
        if args.get("dry_run"):
            argv.append("--dry-run")
    raw = run_blood(blood, argv, cwd, _timeout(args, ctx))
    if not raw.get("ok", False):
        return _failure(raw)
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
    return payload


@plugin.tool(toolset=TOOLSET, emoji="🩸", summary="Build a Blood program")
def blood_build(ctx: ToolCall, inputs: BloodBuildInputs) -> dict[str, Any]:
    """Build a Blood program with `blood build [ENTRY] [-o OUT] [--emit KIND] [--target TRIPLE]`."""
    blood, error = _blood_for(ctx)
    if error:
        return error
    args = inputs.model_dump()
    cwd, error = _resolve_cwd(args)
    if error:
        return error
    argv = ["build"]
    if args.get("entry"):
        argv.append(str(args["entry"]))
    if args.get("out"):
        argv += ["-o", str(args["out"])]
    if args.get("emit"):
        argv += ["--emit", str(args["emit"])]
    if args.get("target"):
        argv += ["--target", str(args["target"])]
    if args.get("dev"):
        argv.append("--dev")
    if args.get("release"):
        argv.append("--release")
    raw = run_blood(blood, argv, cwd, _timeout(args, ctx))
    if not raw.get("ok", False):
        return _failure(raw)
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
    return payload


@plugin.tool(toolset=TOOLSET, emoji="🩸", summary="Run a Blood program")
def blood_run(ctx: ToolCall, inputs: BloodRunInputs) -> dict[str, Any]:
    """Run a Blood program with `blood run [ENTRY] [-- ARGS...]` and return its stdout/stderr and exit code."""
    blood, error = _blood_for(ctx)
    if error:
        return error
    args = inputs.model_dump()
    cwd, error = _resolve_cwd(args)
    if error:
        return error
    argv = ["run"]
    if args.get("entry"):
        argv.append(str(args["entry"]))
    if args.get("release"):
        argv.append("--release")
    if args.get("symbols"):
        argv.append("--symbols")
    if args.get("target"):
        argv += ["--target", str(args["target"])]
    run_args = [str(a) for a in args.get("args") or []]
    if run_args:
        argv.append("--")
        argv += run_args
    raw = run_blood(blood, argv, cwd, _timeout(args, ctx))
    if not raw.get("ok", False):
        return _failure(raw)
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
    return payload


@plugin.tool(toolset=TOOLSET, emoji="🩸", summary="Read Blood docs and code maps")
def blood_inspect(ctx: ToolCall, inputs: BloodInspectInputs) -> dict[str, Any]:
    """Read Blood's own documentation and code map: action=show (one definition, with --docs),
    action=map (signatures and structure of paths/globs), action=guide (offline topic guide)."""
    blood, error = _blood_for(ctx)
    if error:
        return error
    args = inputs.model_dump()
    action = args["action"]
    if action == "guide":
        topic = str(args.get("topic") or "list")
        raw = run_blood(blood, ["guide", topic], Path.cwd(), _timeout(args, ctx))
        if not raw.get("ok", False):
            return _failure(raw)
        out, out_clipped = _clip(raw.get("stdout", ""), 16000)
        return {
            "ok": raw["exit_code"] == 0,
            "exit_code": raw["exit_code"],
            "topic": topic,
            "stdout": out,
            "truncated": out_clipped,
        }
    cwd, error = _resolve_cwd(args)
    if error:
        return error
    argv = [action]
    query = str(args.get("query") or "").strip()
    if query:
        argv.append(query)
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
    raw = run_blood(blood, argv, cwd, _timeout(args, ctx))
    if not raw.get("ok", False):
        return _failure(raw)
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
    return payload


__all__ = ["plugin", "PLUGIN_NAME", "TOOLSET"]
