"""One-click start: address choice, token, taking over a running daemon, and checking that bots really joined."""

import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

import daemon.__main__ as cli
import setup_gui as g
from sim_gmod import SimGMod

VPN, LAN = "100.100.1.2", "10.1.2.3"


@pytest.fixture(autouse=True)
def private_files(tmp_path, monkeypatch):
    """Never touch the real data/ folder or a daemon the developer has running."""
    monkeypatch.setattr(g, "DAEMON_INFO", tmp_path / "gui" / "daemon.json")
    monkeypatch.setattr(g, "TOKEN_FILE", tmp_path / "gui" / "token")
    monkeypatch.setattr(g, "game_running", lambda: False)
    monkeypatch.setattr(g, "launch_gmod", lambda m: pytest.fail("tests must not launch the game"))


@pytest.fixture
def gmod(tmp_path):
    d = tmp_path / "steamapps" / "common" / "GarrysMod"
    (d / "garrysmod" / "addons").mkdir(parents=True)
    return str(d)


def proton(gmod):
    (Path(gmod).parents[1] / "compatdata" / g.GMOD_APPID).mkdir(parents=True)


def settings(gmod, **kw):
    return {"gmod": gmod, "host": g.LOOPBACK, "brain": "mock", "bots": ["alex"], "map": "gm_construct",
            "launch": False, "token": "", **kw}


# ---------- address ----------
def test_address_that_already_works_wins_over_saved_loopback(gmod):
    proton(gmod)
    g.write_game_files(gmod, VPN, "t")
    assert g.pick_host(gmod, g.LOOPBACK, [LAN, VPN]) == VPN


def test_proton_prefers_vpn_then_lan_and_native_uses_loopback(gmod):
    assert g.pick_host(gmod, "", [LAN, VPN]) == g.LOOPBACK
    proton(gmod)
    assert g.pick_host(gmod, g.LOOPBACK, [LAN, VPN]) == VPN
    assert g.pick_host(gmod, g.LOOPBACK, [LAN]) == LAN
    assert g.pick_host(gmod, "", []) == g.LOOPBACK


def test_vanished_address_is_not_silently_replaced_at_start(gmod, monkeypatch):
    monkeypatch.setattr(g, "local_ips", lambda: [LAN])
    logs = []
    r = g.Runner(logs.append)
    monkeypatch.setattr(r, "_spawn_daemon", lambda *a: pytest.fail("must not start"))
    r.start(settings(gmod, host=VPN))
    r.thread.join(10)
    assert any(m.startswith("ERROR") and VPN in m for m in logs)


def test_container_bridges_are_not_offered(monkeypatch):
    out = ("1: lo    inet 127.0.0.1/8 scope host lo\n3: wlan0    inet 10.1.2.3/24 brd x\n"
           "4: docker0    inet 172.17.0.1/16 brd x\n5: br-9f    inet 172.18.0.1/16 brd x\n6: tailscale0    inet 100.100.1.2/32\n")
    monkeypatch.setattr(g.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout=out))
    assert sorted(g.local_ips()) == sorted([LAN, VPN])


def test_find_gmod_prefers_the_install_that_has_the_addon(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    for lib in (a, b):
        (lib / "steamapps/common/GarrysMod/garrysmod/addons").mkdir(parents=True)
    g.install_addon(str(a / "steamapps/common/GarrysMod"))
    os.utime(a / "steamapps/common/GarrysMod/garrysmod", (1, 1))
    assert g.find_gmod([a, b]) == str(a / "steamapps/common/GarrysMod")


# ---------- token ----------
def test_token_is_never_number_like_and_is_stable():
    g.TOKEN_FILE.parent.mkdir(parents=True)
    g.TOKEN_FILE.write_text("12e34abc\n")
    tok = g.ensure_token()
    assert tok.startswith("gmai_") and len(tok) > 30
    assert g.ensure_token() == tok == g.read_token()
    if sys.platform != "win32":
        assert g.TOKEN_FILE.stat().st_mode & 0o777 == 0o600


# ---------- a daemon that outlived the window ----------
def free_port():
    with socket.socket() as s:
        s.bind((g.LOOPBACK, 0))
        return s.getsockname()[1]


@pytest.fixture
def project(tmp_path, monkeypatch):
    """A config of its own, so a real daemon can run without touching the user's data."""
    port = free_port()
    (tmp_path / "p.md").write_text("Test bot.")
    cfg = tmp_path / "gmai.json"
    cfg.write_text(json.dumps({
        "server": {"port": port, "token_env": "GMAI_TOKEN"}, "data_dir": str(tmp_path / "gui"),
        "providers": {"mock": {"type": "mock"}, "other": {"type": "mock"},
                      "keyed": {"type": "openai", "base_url": "http://127.0.0.1:1/v1", "model": "m",
                                "api_key_env": "GMAI_TEST_MISSING_KEY"}},
        "bots": [{"id": "alex", "name": "alex", "personality": "p.md", "provider": "other"}]}))
    monkeypatch.setattr(g, "CONFIG", cfg)
    monkeypatch.setattr(g, "PORT", port)
    yield cfg
    found = g.running_daemon()
    if found:
        g.stop_pid(found[0])


needs_ps = pytest.mark.skipif(sys.platform == "win32", reason="needs /proc or ps")


@needs_ps
def test_new_window_can_restart_and_stop_a_daemon_from_an_old_one(project, gmod, monkeypatch):
    def start(brain):
        logs = []
        r = g.Runner(logs.append)
        monkeypatch.setattr(r, "_wait_connected", lambda *a: None)
        monkeypatch.setattr(r, "_join_bots", lambda *a: None)
        r.start(settings(gmod, brain=brain))
        r.thread.join(25)
        assert not any(m.startswith("ERROR") for m in logs), logs
        return logs

    start("mock")
    first = g.running_daemon()
    assert first and g.health(g.LOOPBACK, "")["bots"]["alex"]["provider"] == "mock"
    start("mock")
    assert g.running_daemon() == first  # nothing to change: left alone
    logs = start("config")
    second = g.running_daemon()
    assert second and second[0] != first[0] and any("restarting" in m for m in logs)
    assert g.health(g.LOOPBACK, "")["bots"]["alex"]["provider"] == "other"
    g.Runner(lambda m: None).stop(settings(gmod))
    assert g.running_daemon() is None and g.health(g.LOOPBACK, "") is None
    assert not g.DAEMON_INFO.exists()


def quiet_runner(monkeypatch, logs):
    r = g.Runner(logs.append)
    monkeypatch.setattr(r, "_wait_connected", lambda *a: None)
    monkeypatch.setattr(r, "_join_bots", lambda *a: None)
    return r


def test_window_restarts_its_own_daemon_without_process_lookup(project, gmod, monkeypatch):
    """Windows has no /proc or ps: the window must still manage the daemon it started."""
    monkeypatch.setattr(g, "_command_line", lambda pid: [])
    logs = []
    r = quiet_runner(monkeypatch, logs)
    r.start(settings(gmod))
    r.thread.join(25)
    first = r.proc
    try:
        r.start(settings(gmod, brain="config"))
        r.thread.join(25)
        assert first.poll() is not None and r.proc is not first, logs
        assert g.health(g.LOOPBACK, "")["bots"]["alex"]["provider"] == "other"
    finally:
        r.stop(settings(gmod))
        if first.poll() is None:
            first.kill()
    assert g.health(g.LOOPBACK, "") is None


@needs_ps
def test_window_forgets_its_dead_daemon_when_another_one_is_used(project, gmod, monkeypatch):
    r = quiet_runner(monkeypatch, [])
    r.proc = subprocess.Popen([sys.executable, "-c", "pass"])
    r.proc.wait()
    g.Runner(lambda m: None)._spawn_daemon(settings(gmod), g.LOOPBACK, "")
    r.start(settings(gmod))
    r.thread.join(25)
    assert r.proc is None


def test_addon_copy_is_replaced_only_when_outdated_and_is_backed_up(gmod, tmp_path, monkeypatch):
    monkeypatch.setattr(g, "BACKUP_DIR", tmp_path / "backup")
    shutil.copytree(g.ADDON_SRC, g.addon_dir(gmod))
    mine = g.addon_dir(gmod) / "my_edit.lua"
    mine.write_text("-- mine")
    assert g.update_addon(gmod) == "" and mine.exists()
    core = g.addon_dir(gmod) / "lua" / "gmai" / "sv_core.lua"
    core.write_text(core.read_text(encoding="utf-8").replace(g.addon_version(g.ADDON_SRC), "0.0.1"), encoding="utf-8")
    assert g.update_addon(gmod)
    assert g.addon_version(g.addon_dir(gmod)) == g.addon_version(g.ADDON_SRC) != ""
    assert [p.read_text() for p in (tmp_path / "backup").rglob("my_edit.lua")] == ["-- mine"]


@needs_ps
def test_stale_pid_of_another_program_is_never_touched():
    g.DAEMON_INFO.parent.mkdir(parents=True)
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        g.DAEMON_INFO.write_text(json.dumps({"pid": other.pid, "url": "http://127.0.0.1:1"}))
        assert g.running_daemon() is None
        for junk in ("", "[]", '{"pid": "x"}', '{"pid": -1, "url": ""}'):
            g.DAEMON_INFO.write_text(junk)
            assert g.running_daemon() is None
    finally:
        other.kill()
        other.wait()


def test_missing_key_is_reported_before_anything_starts(project, gmod):
    logs = []
    r = g.Runner(logs.append)
    r.start(settings(gmod, brain="keyed"))
    r.thread.join(20)
    assert r.proc is None and any("GMAI_TEST_MISSING_KEY" in m for m in logs)


@needs_ps
def test_ctl_finds_the_running_daemon_by_itself(project, gmod, tmp_path, monkeypatch, capsys):
    r = g.Runner(lambda m: None)
    r._spawn_daemon(settings(gmod), g.LOOPBACK, "gmai_secret")
    monkeypatch.setattr(cli, "DATA_DIR", tmp_path / "gui")
    monkeypatch.delenv("GMAI_TOKEN", raising=False)
    assert cli.main(["ctl", "health"]) == 1  # found it, but has no token
    assert "X-GMAI-Token" in capsys.readouterr().out
    g.TOKEN_FILE.write_text("gmai_secret\n")
    assert cli.main(["ctl", "health"]) == 0


# ---------- bots really in game ----------
class FakeGame:
    def __init__(self, monkeypatch, **health):
        self.h = {"ok": True, "paused": False, "game_enabled": True, "max_players": 8,
                  "bots": {"alex": {"in_game": False}, "mira": {"in_game": False}}, **health}
        self.sent, self.joins = [], True
        monkeypatch.setattr(g, "health", lambda *a, **k: self.h)
        monkeypatch.setattr(g, "api", self.api)

    def api(self, host, path, token, body=None, timeout=2.0):
        self.sent.append(body)
        if body.get("command") == "enable":
            self.h["game_enabled"] = True
        if "paused" in body:
            self.h["paused"] = body["paused"]
        if body.get("command") == "add" and self.joins:
            self.h["bots"][body["args"][0]]["in_game"] = True
        return {"ok": True}


def test_join_lifts_kill_switch_and_waits_for_the_bots(monkeypatch):
    game = FakeGame(monkeypatch, paused=True, game_enabled=False)
    logs = []
    g.Runner(logs.append)._join_bots(g.LOOPBACK, "", ["alex", "mira"])
    assert not game.h["paused"] and game.h["game_enabled"]
    assert any("in the game" in m and "alex" in m and "mira" in m for m in logs)


def test_join_failure_and_single_player_are_reported(monkeypatch):
    game = FakeGame(monkeypatch)
    game.joins = False
    with pytest.raises(RuntimeError, match="alex.*did not join"):
        g.Runner(lambda m: None)._join_bots(g.LOOPBACK, "", ["alex"], timeout=0.3)
    FakeGame(monkeypatch, max_players=1)
    with pytest.raises(RuntimeError, match="multiplayer"):
        g.Runner(lambda m: None)._join_bots(g.LOOPBACK, "", ["alex"])


class SimWithCommands(SimGMod):
    """A game that finds the daemon through the files the window wrote and obeys its commands."""

    def _post(self, path, body):
        if path == "/v1/hello":
            body["fresh"] = True
        r = super()._post(path, body)
        for c in r.get("commands", []):
            if c["command"] == "add" and c["args"][0] not in self.spawned:
                self.add_bot(c["args"][0])
        return r


@needs_ps
def test_start_to_ready_and_back_after_a_map_change(project, gmod, monkeypatch):
    logs, done = [], threading.Event()
    r = g.Runner(logs.append)
    r.start(settings(gmod))
    data = Path(gmod) / "garrysmod" / "data"
    end = time.monotonic() + 15
    while g.health(g.LOOPBACK, "") is None and time.monotonic() < end:
        time.sleep(0.1)
    url = (data / "gmai_daemon_url.txt").read_text().strip()
    sim = SimWithCommands(url)
    sim.hello()

    def play():
        while not done.is_set():
            sim.sync()
            time.sleep(0.1)

    t = threading.Thread(target=play)
    t.start()
    try:
        r.thread.join(20)
        assert logs[-1].startswith("READY: alex"), logs
    finally:
        done.set()
        t.join(5)
    sim2 = SimWithCommands(url)  # new map: the addon starts from scratch
    sim2.hello()
    sim2.sync()
    assert "alex" in sim2.spawned


def test_change_map_goes_through_the_daemon(monkeypatch):
    game = FakeGame(monkeypatch)
    g.Runner(lambda m: None).change_map(settings(""), "gm_genesis")
    assert game.sent == [{"command": "map", "args": ["gm_genesis"]}]
    from daemon.server import ADMIN_COMMANDS
    assert "map" in ADMIN_COMMANDS
    with pytest.raises(ValueError):
        g.Runner(lambda m: None).change_map(settings(""), "x; quit")


# ---------- desktop icon ----------
def test_desktop_icon_starts_this_window(tmp_path):
    paths = g.install_icon([tmp_path / "apps", tmp_path / "Desktop"])
    assert len(paths) == 2
    text = paths[0].read_text()
    assert "[Desktop Entry]" in text and str(g.ROOT / "setup_gui.py") in text and "Terminal=false" in text


def test_every_offered_brain_exists_in_the_shipped_config():
    providers = json.loads(g.CONFIG.read_text(encoding="utf-8"))["providers"]
    names = [name for _, name, _ in g.BRAINS]
    assert "config" in names and "external" not in names
    assert set(names) - {"config"} <= set(providers)


def test_stop_is_quick():
    t0 = time.monotonic()
    g.stop_pid(2 ** 22 + 12345)  # no such process
    assert time.monotonic() - t0 < 2
