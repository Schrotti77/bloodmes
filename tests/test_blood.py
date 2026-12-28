"""Offline test suite for the blood plugin (runs with or without pytest).

Loads the package by path, registers it through a FakeCtx that mirrors PluginContext, then drives
the recorded handlers directly and asserts on the JSON they return. Needs a real local blood
install for the integration checks; those skip cleanly when none is found.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

_PKG_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_PKG_DIR.parent))

_spec = importlib.util.spec_from_file_location(
    "bloodmes",
    _PKG_DIR / "__init__.py",
    submodule_search_locations=[str(_PKG_DIR)],
)
blood = importlib.util.module_from_spec(_spec)
sys.modules["bloodmes"] = blood
_spec.loader.exec_module(blood)


class FakeCtx:
    """Mirrors the PluginContext surface the plugin uses (get_config is a per-key getter)."""

    def __init__(self, settings: dict | None = None):
        self.settings = dict(settings or {})
        self.tools: dict[str, dict] = {}
        self.skills: list[dict] = []

    def get_config(self, key: str, default=None):
        return self.settings.get(key, default)

    def register_tool(self, name, toolset=None, schema=None, handler=None, **kw):
        self.tools[name] = {"toolset": toolset, "schema": schema, "handler": handler, **kw}
        return None

    def register_skill(self, name, path, description="", **kw):
        self.skills.append({"name": name, "path": str(path), "description": description})
        return None


def _manifest_tools() -> list[str]:
    text = (_PKG_DIR / "plugin.yaml").read_text(encoding="utf-8")
    lines = text.splitlines()
    out: list[str] = []
    grab = False
    for line in lines:
        if line.startswith("provides_tools:"):
            grab = True
            continue
        if grab:
            if line.strip().startswith("- "):
                out.append(line.strip()[2:].strip())
            else:
                break
    return out


def _registered() -> tuple[FakeCtx, dict]:
    ctx = FakeCtx()
    blood.register(ctx)
    return ctx, ctx.tools


def _call(tools: dict, name: str, args: dict | None = None) -> dict:
    out = tools[name]["handler"](args or {})
    assert isinstance(out, str), f"{name} returned {type(out)}, not str"
    parsed = json.loads(out)
    assert isinstance(parsed, dict)
    return parsed


# ------------------------------------------------------------------ tests


def test_manifest_matches_registration():
    ctx, tools = _registered()
    declared = _manifest_tools()
    assert declared == sorted(declared, key=lambda s: declared.index(s))
    assert set(declared) == set(tools), f"manifest {declared} vs registered {list(tools)}"
    for name, entry in tools.items():
        assert entry["schema"]["name"] == name
        assert entry["toolset"] == "blood"
    assert ctx.skills and ctx.skills[0]["name"] == "blood"
    assert Path(ctx.skills[0]["path"]).is_file()


def test_schema_shapes():
    _, tools = _registered()
    for name, entry in tools.items():
        params = entry["schema"]["parameters"]
        assert params["type"] == "object"
        assert isinstance(params.get("properties"), dict)
        assert isinstance(params.get("required"), list)
        for req in params["required"]:
            assert req in params["properties"], f"{name}: required {req} missing from properties"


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
    # An explicit setting wins over the PATH lookup.
    assert blood.find_blood(found) == found
    # A bogus setting falls back rather than failing.
    assert blood.find_blood("C:/does/not/exist/blood.exe") == found


def test_status_reports_version():
    _, tools = _registered()
    r = _call(tools, "blood_status")
    if r.get("error") == "blood_not_found":
        print("  (skip) no local blood install")
        return
    assert r["ok"] is True
    assert "blood" in r["version"].lower()
    if os.name == "nt" and Path("C:/Program Files/LLVM/bin/clang.exe").is_file():
        assert r["clang"] and r["lld_link"], r


def test_error_paths():
    _, tools = _registered()
    r = _call(tools, "blood_new", {})
    assert r["ok"] is False and r["error"] == "missing_argument"
    r = _call(tools, "blood_test", {"project": "C:/definitely/not/here"})
    assert r["ok"] is False and r["error"] == "project_not_found"
    r = _call(tools, "blood_test", {"project": str(_PKG_DIR)})  # no package.blood here
    if r.get("error") != "blood_not_found":
        assert r["ok"] is False and r["error"] == "no_manifest"
    r = _call(tools, "blood_check", {"mode": "nope"})
    assert r["ok"] is False and r["error"] == "bad_argument"


def test_integration_project():
    """Create a throwaway project with the real blood CLI and exercise every tool on it."""
    _, tools = _registered()
    if blood.find_blood() is None:
        print("  (skip) no local blood install")
        return
    base = Path(tempfile.mkdtemp(prefix="blood_plugin_"))
    proj = base / "hello"
    r = _call(tools, "blood_new", {"path": str(proj)})
    assert r["ok"] is True, r
    assert (proj / "package.blood").is_file()
    assert "main.blood" in r["files"]

    r = _call(tools, "blood_test", {"project": str(proj)})
    assert r["ok"] is True, r
    assert r["summary"] and r["summary"]["failed"] == 0 and r["summary"]["passed"] >= 1

    r = _call(tools, "blood_test", {"project": str(proj), "list_only": True})
    assert r["ok"] is True, r
    assert "greets" in r["stdout"] and r["summary"]["listed"] >= 1

    r = _call(tools, "blood_check", {"project": str(proj), "mode": "check"})
    assert r["ok"] is True, r
    r = _call(tools, "blood_check", {"project": str(proj), "mode": "lint"})
    assert r["ok"] is True, r

    r = _call(tools, "blood_inspect", {"action": "guide", "topic": "std"})
    assert r["ok"] is True and "std" in r["stdout"].lower()

    r = _call(tools, "blood_run", {"project": str(proj)})
    assert r["ok"] is True, r
    assert r["stdout"].strip(), "blood run produced no stdout"

    r = _call(tools, "blood_build", {"project": str(proj), "out": "hello.exe", "release": True})
    assert r["ok"] is True, r
    if os.name == "nt":
        assert r["artifact_exists"] is True

    # A property test that fails must surface as ok=False with failed=1.
    test_file = proj / "probe_tests.blood"
    test_file.write_text(
        'test "always fails" {\n    let n: u64 = 1\n    assert n == 2\n}\n', encoding="utf-8"
    )
    r = _call(tools, "blood_test", {"project": str(proj), "targets": ["probe_tests.blood"]})
    assert r["ok"] is False and r["summary"]["failed"] == 1, r

    # Cleanup: remove the throwaway tree.
    import shutil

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
