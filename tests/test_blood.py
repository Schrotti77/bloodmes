"""Offline test suite for the BLOODMES plugin (SDK declarations + real blood CLI).

Run with the Python that ships Hermes Agent, or add the Hermes checkout to PYTHONPATH:

    python tests/test_blood.py

Needs `hermes_sdk` (bundled with Hermes Agent >= 1.1.0). Tests that need a real `blood`
executable skip cleanly when none is found.
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import sys
import tempfile
from pathlib import Path

_PKG_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_PKG_DIR.parent))


def _ensure_sdk() -> None:
    """Make `hermes_sdk` importable when Hermes Agent lives next to this Python."""
    try:
        import hermes_sdk  # noqa: F401

        return
    except ImportError:
        pass
    candidates: list[Path] = []
    env_home = os.environ.get("HERMES_HOME")
    if env_home:
        candidates.append(Path(env_home) / "hermes-agent")
    candidates.append(Path(sys.executable).resolve().parents[2])
    candidates.append(Path.home() / ".hermes" / "hermes-agent")
    local = os.environ.get("LOCALAPPDATA")
    if local:
        candidates.append(Path(local) / "hermes" / "hermes-agent")
    for cand in candidates:
        try:
            if (cand / "hermes_sdk" / "__init__.py").is_file():
                sys.path.insert(0, str(cand))
                return
        except OSError:
            continue


_ensure_sdk()

try:
    from hermes_sdk import Plugin
    from hermes_sdk.testing import FakeServices, TestHost
except ImportError:  # pragma: no cover - environment without Hermes Agent
    print("SKIP: hermes_sdk is not importable. Run this with Hermes Agent's Python or set PYTHONPATH to the Hermes checkout.")
    raise SystemExit(0)

_spec = importlib.util.spec_from_file_location(
    "bloodmes",
    _PKG_DIR / "__init__.py",
    submodule_search_locations=[str(_PKG_DIR)],
)
blood = importlib.util.module_from_spec(_spec)
sys.modules["bloodmes"] = blood
_spec.loader.exec_module(blood)


# ------------------------------------------------------------------ helpers


def _manifest_tools() -> list[str]:
    text = (_PKG_DIR / "plugin.yaml").read_text(encoding="utf-8")
    out: list[str] = []
    grab = False
    for line in text.splitlines():
        if line.startswith("provides_tools:"):
            grab = True
            continue
        if grab:
            if line.strip().startswith("- "):
                out.append(line.strip()[2:].strip())
            else:
                break
    return out


def _host(settings: dict | None = None) -> TestHost:
    return TestHost(blood.plugin, services=FakeServices(settings=settings or {}))


def _call(host: TestHost, name: str, args: dict | None = None) -> dict:
    result = host.call_tool(name, args or {})
    assert isinstance(result, dict), f"{name} returned {type(result).__name__}, expected dict"
    return result


# ------------------------------------------------------------------ tests


def test_manifest_matches_declarations():
    names = [tool.name for tool in blood.plugin.tools]
    declared = _manifest_tools()
    assert set(names) == set(declared), f"manifest {declared} vs plugin {names}"
    assert len(names) == len(declared) == 7
    for tool in blood.plugin.tools:
        assert tool.toolset == "blood", f"{tool.name} has toolset {tool.toolset!r}"
        assert tool.emoji == "🩸"
    skills = [ext for ext in blood.plugin.extensions if type(ext).__name__ == "Skill"]
    assert len(skills) == 1 and skills[0].name == "blood", f"skills: {skills}"
    assert (_PKG_DIR / skills[0].path).is_file()


def test_manifest_version_and_floor():
    text = (_PKG_DIR / "plugin.yaml").read_text(encoding="utf-8")
    assert "version: 0.3.1" in text
    assert 'requires_hermes: ">=1.1.0"' in text
    assert "name: bloodmes" in text


def test_schema_shapes():
    for tool in blood.plugin.tools:
        schema = tool.schema
        params = schema["parameters"]
        assert params["type"] == "object", f"{tool.name}: parameters not an object"
        assert isinstance(params.get("properties"), dict)
        assert isinstance(params.get("required"), list)
        for req in params["required"]:
            assert req in params["properties"], f"{tool.name}: required {req} missing from properties"
        assert tool.description.strip(), f"{tool.name} has no description"


def test_parse_test_summary():
    line = "ok listed=0 picked=2 executed=2 passed=1 failed=1 skipped=0 refused=0"
    s = blood.parse_test_summary("noise\n" + line + "\n", "")
    assert s["status"] == "ok" and s["passed"] == 1 and s["failed"] == 1
    s2 = blood.parse_test_summary("", "ok listed=1 picked=1 executed=1 passed=1 failed=0 skipped=0 refused=0 cached=1")
    assert s2["cached"] == 1
    assert blood.parse_test_summary("nothing here", "") is None


def test_find_blood_and_missing_setting():
    found = blood.find_blood()
    if found is None:
        print("  (skip) no local blood install")
        return
    assert Path(found).is_file()
    assert blood.find_blood(found) == found
    assert blood.find_blood("C:/does/not/exist/blood.exe") == found


def test_status_reports_version():
    with _host() as host:
        r = _call(host, "blood_status")
    if r.get("error") == "blood_not_found":
        print("  (skip) no local blood install")
        return
    assert r["ok"] is True
    assert "blood" in r["version"].lower()
    if os.name == "nt" and Path("C:/Program Files/LLVM/bin/clang.exe").is_file():
        assert r["clang"] and r["lld_link"], r


def test_error_paths():
    with _host() as host:
        r = _call(host, "blood_test", {"project": "C:/definitely/not/here"})
        assert r["ok"] is False and r["error"] == "project_not_found"
        r = _call(host, "blood_check", {"project": str(_PKG_DIR)})  # no package.blood here
        if r.get("error") != "blood_not_found":
            assert r["ok"] is False and r["error"] == "no_manifest"
        # Invalid model arguments are refused before the tool runs.
        raised = False
        try:
            host.call_tool("blood_new", {})
        except Exception as exc:  # ArgumentError
            raised = "invalid arguments" in str(exc).lower() or "blood_new" in str(exc)
        assert raised, "blood_new with no path should be refused"


def test_integration_project():
    """Create a throwaway project with the real blood CLI and exercise every tool on it."""
    if blood.find_blood() is None:
        print("  (skip) no local blood install")
        return
    base = Path(tempfile.mkdtemp(prefix="blood_plugin_"))
    proj = base / "hello"
    try:
        with _host() as host:
            r = _call(host, "blood_new", {"path": str(proj)})
            assert r["ok"] is True, r
            assert (proj / "package.blood").is_file()
            assert "main.blood" in r["files"]

            r = _call(host, "blood_test", {"project": str(proj)})
            assert r["ok"] is True, r
            assert r["summary"] and r["summary"]["failed"] == 0 and r["summary"]["passed"] >= 1

            r = _call(host, "blood_test", {"project": str(proj), "list_only": True})
            assert r["ok"] is True, r
            assert "greets" in r["stdout"] and r["summary"]["listed"] >= 1

            r = _call(host, "blood_check", {"project": str(proj), "mode": "check"})
            assert r["ok"] is True, r
            r = _call(host, "blood_check", {"project": str(proj), "mode": "lint"})
            assert r["ok"] is True, r

            r = _call(host, "blood_inspect", {"action": "guide", "topic": "std"})
            assert r["ok"] is True and "std" in r["stdout"].lower()

            r = _call(host, "blood_run", {"project": str(proj)})
            assert r["ok"] is True, r
            assert r["stdout"].strip(), "blood run produced no stdout"

            r = _call(host, "blood_build", {"project": str(proj), "out": "hello.exe", "release": True})
            assert r["ok"] is True, r
            if os.name == "nt":
                assert r["artifact_exists"] is True

            # A failing test must surface as ok=False with failed=1.
            (proj / "probe_tests.blood").write_text(
                'test "always fails" {\n    let n: u64 = 1\n    assert n == 2\n}\n', encoding="utf-8"
            )
            r = _call(host, "blood_test", {"project": str(proj), "targets": ["probe_tests.blood"]})
            assert r["ok"] is False and r["summary"]["failed"] == 1, r
    finally:
        shutil.rmtree(base, ignore_errors=True)


def _main() -> int:
    funcs = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    failures = 0
    for fn in funcs:
        try:
            fn()
            print(f"ok   {fn.__name__}")
        except AssertionError as exc:
            failures += 1
            print(f"FAIL {fn.__name__}: {exc}")
        except Exception as exc:  # noqa: BLE001
            failures += 1
            print(f"FAIL {fn.__name__}: {type(exc).__name__}: {exc}")
    print(f"{len(funcs) - failures}/{len(funcs)} passed")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(_main())
