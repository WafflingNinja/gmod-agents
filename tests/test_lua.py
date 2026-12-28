"""Runs the Lua addon under LuaJIT with a stubbed GMod API (syntax, load order, A*)."""

import shutil
import subprocess

import pytest

from conftest import ROOT

LUA = ROOT / "addon" / "gmod_agents" / "lua"
LUAJIT = shutil.which("luajit")


@pytest.mark.skipif(LUAJIT is None, reason="luajit not installed")
def test_every_lua_file_compiles():
    for f in sorted(LUA.rglob("*.lua")):
        r = subprocess.run([LUAJIT, "-bl", str(f)], capture_output=True, text=True)
        assert r.returncode == 0, f"{f}: {r.stderr}"


@pytest.mark.skipif(LUAJIT is None, reason="luajit not installed")
def test_lua_stubbed_suite():
    r = subprocess.run([LUAJIT, str(ROOT / "tests" / "lua" / "run_tests.lua"), str(LUA)],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "0 failed" in r.stdout


def test_daemon_tools_and_lua_handlers_match():
    import re

    from daemon.tools import DAEMON_ONLY, TOOLS_BY_NAME, PROP_KINDS, WEAPONS
    src = (LUA / "gmai" / "sv_actions.lua").read_text()
    lua_actions = {a or b for a, b in re.findall(r"^(?:function A\.(\w+)|A\.(\w+) = )", src, re.M)}
    lua_bound = set(TOOLS_BY_NAME) - DAEMON_ONLY
    assert lua_bound | {"typing", "thinking"} == lua_actions
    core = (LUA / "gmai" / "sv_core.lua").read_text()
    from daemon.tools import STRUCTURES
    build = (ROOT / "addon/gmod_agents/lua/gmai/sv_build.lua").read_text(encoding="utf-8")
    for structure in STRUCTURES:
        assert f"PLANS.{structure} = function" in build, structure
    for kind in PROP_KINDS:
        assert re.search(rf'^\s*{kind} = "models/', core, re.M), kind
    for w in WEAPONS:
        assert f'{w} = "' in core or f'["{w}"] = "' in core, w
