"""End-to-end: real daemon process (mock provider) + simulated GMod client over HTTP."""

import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.request

import pytest

from conftest import ROOT
from daemon.config import load_config
from sim_gmod import SimGMod

needs_sigint = pytest.mark.skipif(sys.platform == "win32", reason="the daemon is stopped with SIGINT, not available on Windows")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _start(args, port, log_path):
    """Start the daemon with its output going to a file (an unread PIPE would eventually block it)."""
    with open(log_path, "w", encoding="utf-8") as log:
        proc = subprocess.Popen([sys.executable, "-m", "daemon", *args, "--port", str(port)], cwd=ROOT,
                                stdout=log, stderr=subprocess.STDOUT, text=True)
    url = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            urllib.request.urlopen(url + "/v1/health", timeout=1)
            return proc, url
        except OSError:
            if proc.poll() is not None:
                raise RuntimeError(log_path.read_text(encoding="utf-8"))
            time.sleep(0.05)
    proc.kill()
    raise RuntimeError("daemon did not start")


def _stop(proc, log_path) -> str:
    proc.send_signal(signal.SIGINT)
    proc.wait(timeout=10)
    return log_path.read_text(encoding="utf-8")


def _env_without(*names) -> dict:
    return {k: v for k, v in os.environ.items() if k not in names}


@pytest.fixture
def daemon_proc(tmp_path):
    (tmp_path / "p.md").write_text("Personality: test.", encoding="utf-8")
    cfg = {
        "data_dir": str(tmp_path / "data"),
        "base_prompt": str(ROOT / "config" / "personalities" / "_base.md"),
        "defaults": {"think_interval": 0.2, "idle_interval": 60, "min_think_gap": 0.2,
                     "typing_cps": 30, "chattiness": 0.0, "reply_to_bots": 0.0},
        "bots": [{"id": "alex", "name": "alex", "personality": "p.md", "provider": "mock"},
                 {"id": "mira", "name": "mira", "personality": "p.md", "provider": "mock"}],
    }
    path = tmp_path / "cfg.json"
    path.write_text(json.dumps(cfg), encoding="utf-8")
    log_path = tmp_path / "daemon.out"
    proc, url = _start(["run", "--config", str(path), "--seed", "3"], _free_port(), log_path)
    yield proc, url, tmp_path, log_path
    if proc.poll() is None:
        _stop(proc, log_path)


def _says(actions, bot):
    return [a["args"]["text"] for a in actions if a["bot"] == bot and a["tool"] == "say"]


@needs_sigint
def test_full_session(daemon_proc):
    proc, url, tmp, log_path = daemon_proc
    sim = SimGMod(url)
    assert {b["id"] for b in sim.hello()["roster"]} == {"alex", "mira"}
    sim.add_bot("alex")
    sim.add_bot("mira")
    sim.run_for(1.0)  # first looks

    # 1. move + chat reply, with typing delay
    sim.chat("alex follow me")
    got = sim.wait_for(lambda g: _says(g, "alex"), timeout=8)
    tools = [(a["bot"], a["tool"]) for a in got]
    assert ("alex", "follow") in tools and ("alex", "typing") in tools
    assert _says(got, "alex") == ["ok coming"]
    assert ("mira", "follow") not in tools  # message was for alex
    say_at = next(t for t, a in sim.log if a["tool"] == "say" and a["bot"] == "alex")
    follow_at = next(t for t, a in sim.log if a["tool"] == "follow")
    assert say_at > follow_at  # typing takes time, moving does not
    assert sim.spawned["alex"]["task"]["type"] == "follow"

    # 2. provoked flow: insult -> roast aimed at the insulter; mira stays calm
    sim.chat("alex you're trash")
    got = sim.wait_for(lambda g: _says(g, "alex"), timeout=8)
    assert "human" in _says(got, "alex")[0].lower()
    # 3. apology -> calm again
    sim.chat("sorry alex")
    got = sim.wait_for(lambda g: _says(g, "alex"), timeout=8)
    assert _says(got, "alex") == ["ok fine, we're cool"]

    # 4. building request goes to the right bot
    sim.chat("mira build a tower")
    got = sim.wait_for(lambda g: any(a["tool"] == "build" for a in g), timeout=8)
    assert [a["bot"] for a in got if a["tool"] == "build"] == ["mira"]

    # 5. kill switch: paused daemon sends nothing
    req = urllib.request.Request(url + "/v1/control/pause", json.dumps({"paused": True}).encode(),
                                 {"Content-Type": "application/json"}, method="POST")
    urllib.request.urlopen(req, timeout=5)
    sim.chat("alex jump")
    assert sim.run_for(1.5) == [] and sim.paused

    health = json.loads(urllib.request.urlopen(url + "/v1/health", timeout=5).read())
    assert health["gmod_connected"] and health["bots"]["alex"]["stats"]["calls"] >= 3
    assert health["bots"]["alex"]["stats"]["blocked_says"] == 0

    out = _stop(proc, log_path)
    assert proc.returncode == 0, out
    assert "decided" in out and "-> alex follow" in out
    mem = json.loads((tmp / "data" / "alex.json").read_text(encoding="utf-8"))
    assert mem["players"]["human"]["insults"] == 1 and mem["players"]["human"]["apologies"] == 1


@needs_sigint
def test_shipped_config_runs_out_of_the_box(tmp_path):
    """No keys, no --force-provider: a fresh clone must run."""
    shutil.copytree(ROOT / "config", tmp_path / "config")  # keep runtime memory out of the repo
    cfg_path = tmp_path / "config" / "gmai.json"
    bots = load_config(cfg_path).bots
    log_path = tmp_path / "daemon.out"
    proc, url = _start(["run", "--config", str(cfg_path)], _free_port(), log_path)
    try:
        sim = SimGMod(url)
        assert [b["id"] for b in sim.hello()["roster"]] == [b.id for b in bots]
        bot = bots[-1]
        sim.add_bot(bot.id)
        sim.run_for(0.5)
        sim.chat(f"{bot.name} hey")
        got = sim.wait_for(lambda g: _says(g, bot.id), timeout=15)
        assert _says(got, bot.id)
    finally:
        _stop(proc, log_path)


def _check(cfg_path, *extra, env=None):
    return subprocess.run([sys.executable, "-m", "daemon", "check", "--config", str(cfg_path), *extra],
                          cwd=ROOT, capture_output=True, text=True, env=env or os.environ.copy())


def _provider_cfg(tmp_path, base_url):
    (tmp_path / "p.md").write_text("Personality: test.", encoding="utf-8")
    cfg = {"data_dir": str(tmp_path / "data"),
           "providers": {"gw": {"type": "openai", "base_url": base_url, "model": "m", "api_key_env": "GMAI_TEST_KEY"}},
           "bots": [{"id": "a", "name": "a", "personality": "p.md", "provider": "gw"}]}
    path = tmp_path / "cfg.json"
    path.write_text(json.dumps(cfg), encoding="utf-8")
    return path


def test_check_command_reports_missing_keys(tmp_path):
    path = _provider_cfg(tmp_path, "http://127.0.0.1:9/v1")
    r = _check(path, env=_env_without("GMAI_TEST_KEY"))
    assert r.returncode == 1 and "MISSING" in r.stdout and "GMAI_TEST_KEY" in r.stdout
    r = _check(path, env={**os.environ, "GMAI_TEST_KEY": "k"})
    assert r.returncode == 0 and "MISSING" not in r.stdout
    assert _check(path, "--force-provider", "mock", env=_env_without("GMAI_TEST_KEY")).returncode == 0


def test_check_command_flags_placeholder_gateway(tmp_path):
    path = _provider_cfg(tmp_path, "https://YOUR-GATEWAY.example/v1")
    r = _check(path, env={**os.environ, "GMAI_TEST_KEY": "k"})
    assert r.returncode == 2 and "placeholder" in r.stderr


def test_shipped_config_check_needs_no_keys():
    r = _check(ROOT / "config" / "gmai.json", env=_env_without("DEEPSEEK_API_KEY", "GATEWAY_API_KEY"))
    assert r.returncode == 0 and "MISSING" not in r.stdout
