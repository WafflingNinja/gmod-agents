"""End-to-end: real daemon process (mock provider) + simulated GMod client over HTTP."""

import json
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.request

import pytest

from conftest import ROOT
from sim_gmod import SimGMod


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _start(args, port):
    proc = subprocess.Popen([sys.executable, "-m", "daemon", *args, "--port", str(port)], cwd=ROOT,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    url = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            urllib.request.urlopen(url + "/v1/health", timeout=1)
            return proc, url
        except OSError:
            if proc.poll() is not None:
                raise RuntimeError(proc.stdout.read())
            time.sleep(0.05)
    proc.kill()
    raise RuntimeError("daemon did not start")


def _stop(proc) -> str:
    proc.send_signal(signal.SIGINT)
    out, _ = proc.communicate(timeout=10)
    return out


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
    port = _free_port()
    proc, url = _start(["run", "--config", str(path), "--seed", "3"], port)
    yield proc, url, tmp_path
    if proc.poll() is None:
        _stop(proc)


def _says(actions, bot):
    return [a["args"]["text"] for a in actions if a["bot"] == bot and a["tool"] == "say"]


def test_full_session(daemon_proc):
    proc, url, tmp = daemon_proc
    sim = SimGMod(url)
    assert set(sim.hello()["roster"][i]["id"] for i in range(2)) == {"alex", "mira"}
    sim.add_bot("alex")
    sim.add_bot("mira")
    sim.run_for(1.0)  # first looks

    # 1. move + chat reply, with typing delay
    sim.chat("alex follow me")
    t0 = time.monotonic()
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
    roast = _says(got, "alex")[0].lower()
    assert "human" in roast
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

    out = _stop(proc)
    assert proc.returncode == 0, out
    assert "decided" in out and "-> alex follow" in out
    mem = json.loads((tmp / "data" / "alex.json").read_text())
    assert mem["players"]["human"]["insults"] == 1 and mem["players"]["human"]["apologies"] == 1
    elapsed = time.monotonic() - t0
    assert elapsed < 40


def test_example_config_runs_in_mock_mode(tmp_path):
    shutil.copytree(ROOT / "config", tmp_path / "config")  # keep runtime memory out of the repo
    port = _free_port()
    proc, url = _start(["run", "--config", str(tmp_path / "config" / "gmai.json"), "--force-provider", "mock"], port)
    try:
        sim = SimGMod(url)
        assert [b["id"] for b in sim.hello()["roster"]] == ["alex", "mira", "dez", "toby"]
        sim.add_bot("dez")
        sim.run_for(0.5)
        sim.chat("dez hey")
        got = sim.wait_for(lambda g: _says(g, "dez"), timeout=15)
        assert _says(got, "dez")
    finally:
        _stop(proc)


def test_check_command_reports_missing_keys():
    r = subprocess.run([sys.executable, "-m", "daemon", "check", "--config", "config/gmai.json"],
                       cwd=ROOT, capture_output=True, text=True, env={"PATH": "/usr/bin:/bin"})
    assert r.returncode == 1 and "MISSING" in r.stdout and "GATEWAY_API_KEY" in r.stdout
    r = subprocess.run([sys.executable, "-m", "daemon", "check", "--config", "config/gmai.json",
                        "--force-provider", "mock"], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0
