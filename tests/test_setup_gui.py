"""Setup GUI logic (no display needed: only the helpers are imported)."""

import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import setup_gui as g  # noqa: E402


@pytest.fixture(autouse=True)
def private_files(tmp_path, monkeypatch):
    """Never touch the real data/ folder or a daemon the developer has running."""
    monkeypatch.setattr(g, "DAEMON_INFO", tmp_path / "gui" / "daemon.json")
    monkeypatch.setattr(g, "TOKEN_FILE", tmp_path / "gui" / "token")


def make_gmod(tmp_path):
    gmod = tmp_path / "GarrysMod"
    (gmod / "garrysmod" / "addons").mkdir(parents=True)
    return str(gmod)


def test_library_paths_reads_extra_steam_libraries(tmp_path):
    steam = tmp_path / "Steam"
    (steam / "steamapps").mkdir(parents=True)
    (steam / "steamapps" / "libraryfolders.vdf").write_text('"libraryfolders"\n{\n "1"\n {\n  "path"\t\t"/games/lib2"\n }\n}\n')
    assert Path("/games/lib2") in g.library_paths([steam])


def test_find_gmod_prefers_most_recently_used(tmp_path):
    import os
    old, new = tmp_path / "a", tmp_path / "b"
    for lib in (old, new):
        (lib / "steamapps" / "common" / "GarrysMod" / "garrysmod").mkdir(parents=True)
    os.utime(old / "steamapps" / "common" / "GarrysMod" / "garrysmod", (1, 1))
    assert g.find_gmod([old, new]) == str(new / "steamapps" / "common" / "GarrysMod")
    assert g.find_gmod([tmp_path / "none"]) == ""


def test_install_and_remove_addon(tmp_path):
    gmod = make_gmod(tmp_path)
    assert g.addon_state(gmod) == "not installed"
    g.install_addon(gmod)
    assert g.addon_state(gmod).startswith("installed")
    assert (g.addon_dir(gmod) / "lua" / "autorun" / "gmai_autorun.lua").exists()
    g.install_addon(gmod)  # re-install over an existing install must work
    g.remove_addon(gmod)
    assert g.addon_state(gmod) == "not installed"
    assert g.ADDON_SRC.exists()  # removing a link must never delete the source


def test_game_files_secret_only_for_network_hosts(tmp_path):
    gmod = make_gmod(tmp_path)
    data = Path(gmod) / "garrysmod" / "data"
    g.write_game_files(gmod, "192.0.2.5", "s3cret")
    assert (data / "gmai_daemon_url.txt").read_text().strip() == f"http://192.0.2.5:{g.PORT}"
    assert (data / "gmai_token.txt").read_text().strip() == "s3cret"
    g.write_game_files(gmod, g.LOOPBACK, "s3cret")
    assert not (data / "gmai_token.txt").exists()


def test_host_label_and_bots():
    assert "this PC only" in g.host_label(g.LOOPBACK)
    assert "VPN/Tailscale" in g.host_label("100.100.1.2")
    assert "LAN" in g.host_label("10.1.2.3")
    from daemon.config import load_config
    assert [b for b, _ in g.read_bots()] == [b.id for b in load_config(g.CONFIG).bots]
    assert any(name == "mock" for _, name, _ in g.BRAINS)


def test_install_and_remove_refuse_empty_path_without_touching_cwd(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for fn in (g.install_addon, g.remove_addon):
        with pytest.raises(ValueError, match="Garry's Mod"):
            fn("")
    assert list(tmp_path.iterdir()) == []


def test_install_and_remove_refuse_folder_without_garrysmod(tmp_path):
    for fn in (g.install_addon, g.remove_addon):
        with pytest.raises(ValueError, match="garrysmod/"):
            fn(str(tmp_path))
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("bad", ["", "gm_construct +quit", "a;b", "../x/y", "map name", "gm_x\n+exec"])
def test_launch_options_rejects_bad_map(bad):
    with pytest.raises(ValueError, match="map"):
        g.launch_options(bad)


def test_launch_options_accepts_normal_maps():
    assert g.launch_options("gm_flatgrass-v2.1").endswith("+map gm_flatgrass-v2.1")


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX modes")
def test_settings_and_token_files_are_private(tmp_path, monkeypatch):
    monkeypatch.setattr(g, "SETTINGS", tmp_path / "data" / "gui_settings.json")
    g.save_settings({"token": "t"})
    assert g.SETTINGS.stat().st_mode & 0o777 == 0o600
    gmod = make_gmod(tmp_path)
    g.write_game_files(gmod, "192.0.2.5", "s3cret")
    assert (Path(gmod) / "garrysmod" / "data" / "gmai_token.txt").stat().st_mode & 0o777 == 0o600


def test_config_port_is_read_from_config(tmp_path, monkeypatch):
    cfg = tmp_path / "c.json"
    monkeypatch.setattr(g, "CONFIG", cfg)
    cfg.write_text('{"server": {"port": 31337}}', encoding="utf-8")
    assert g.config_port() == 31337
    cfg.write_text('{"server": null}', encoding="utf-8")
    assert g.config_port() == 27099
    cfg.write_bytes(b"\xef\xbb\xbf" + b'{"server": {"port": 4000}}')
    assert g.config_port() == 4000
    cfg.unlink()
    assert g.config_port() == 27099


class _Health(BaseHTTPRequestHandler):
    status = 200

    def do_GET(self):
        body = b'{"ok": true, "bots": {"alex": {"provider": "mock"}}}' if self.status == 200 else b"{}"
        self.send_response(self.status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


@pytest.fixture
def health_server(monkeypatch):
    srv = HTTPServer(("127.0.0.1", 0), type("H", (_Health,), {}))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(g, "PORT", srv.server_address[1])
    yield srv
    srv.shutdown()


def test_health_ignores_http_proxy_env(health_server, monkeypatch):
    for var in ("http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY"):
        monkeypatch.setenv(var, "http://127.0.0.1:9")  # nothing listens there
    monkeypatch.delenv("no_proxy", raising=False)
    monkeypatch.delenv("NO_PROXY", raising=False)
    assert g.health(g.LOOPBACK, "")["ok"] is True


def test_health_401_means_daemon_up(health_server):
    health_server.RequestHandlerClass.status = 401
    h = g.health(g.LOOPBACK, "")
    assert h is not None and h["unauthorized"]
    assert g.Runner(lambda m: None).status({"host": g.LOOPBACK, "token": ""}) == (True, False, 0)


def test_health_none_when_nothing_listens(monkeypatch):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        monkeypatch.setattr(g, "PORT", s.getsockname()[1])
    assert g.health(g.LOOPBACK, "") is None


def test_start_does_not_spawn_second_daemon_on_401_and_busy_resets(health_server, tmp_path, monkeypatch):
    health_server.RequestHandlerClass.status = 401
    spawned = []
    logs = []
    r = g.Runner(logs.append)
    monkeypatch.setattr(r, "_spawn_daemon", lambda *a: spawned.append(a))
    gmod = make_gmod(tmp_path)
    s = {"gmod": gmod, "host": g.LOOPBACK, "brain": "mock", "bots": [], "map": "gm_construct", "launch": False, "token": "t"}
    r.start(s)
    r.thread.join(10)
    assert spawned == [] and not r.busy
    assert any("rejected our token" in m for m in logs)


def test_start_warns_when_running_daemon_has_other_brain(health_server, tmp_path, monkeypatch):
    logs = []
    r = g.Runner(logs.append)
    monkeypatch.setattr(r, "_wait_connected", lambda *a: r.cancel.set() or r._check())
    gmod = make_gmod(tmp_path)
    s = {"gmod": gmod, "host": g.LOOPBACK, "brain": "deepseek", "bots": [], "map": "gm_construct", "launch": False, "token": "t"}
    r.start(s)
    r.thread.join(10)
    assert any("WARNING" in m and "mock" in m for m in logs)
    assert not r.busy


def test_start_with_bad_map_or_folder_logs_error_and_is_not_stuck(tmp_path):
    logs = []
    r = g.Runner(logs.append)
    base = {"gmod": "", "host": g.LOOPBACK, "brain": "mock", "bots": [], "map": "gm_construct", "launch": False, "token": "t"}
    r.start({**base, "map": "x +quit"})
    r.thread.join(10)
    r.start({**base})
    r.thread.join(10)
    assert [m.startswith("ERROR") for m in logs] == [True, True] and not r.busy


def test_cancel_stops_the_connect_wait_and_dead_daemon_stops_it_too():
    r = g.Runner(lambda m: None)
    r.cancel.set()
    with pytest.raises(g.Cancelled):
        r._wait_connected(g.LOOPBACK, "", timeout=60)
    r2 = g.Runner(lambda m: None)
    r2.proc = subprocess.Popen([sys.executable, "-c", "pass"])
    r2.proc.wait()
    t0 = time.monotonic()
    with pytest.raises(RuntimeError, match="daemon exited"):
        r2._wait_connected(g.LOOPBACK, "", timeout=60)
    assert time.monotonic() - t0 < 10


def test_stop_cancels_a_running_start(tmp_path, monkeypatch):
    r = g.Runner(lambda m: None)
    started = threading.Event()

    def slow_wait(*a):
        started.set()
        r.cancel.wait(30)
        r._check()

    monkeypatch.setattr(r, "_wait_connected", slow_wait)
    monkeypatch.setattr(r, "_spawn_daemon", lambda *a: None)
    monkeypatch.setattr(g, "health", lambda *a, **k: None)
    s = {"gmod": make_gmod(tmp_path), "host": g.LOOPBACK, "brain": "mock", "bots": [], "map": "gm_construct",
         "launch": False, "token": "t"}
    r.start(s)
    assert started.wait(10)
    t0 = time.monotonic()
    r.stop(s)
    assert time.monotonic() - t0 < 10 and not r.busy


def test_missing_tkinter_prints_hint_and_exits_1(monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "tkinter", None)  # makes `import tkinter` raise ImportError
    with pytest.raises(SystemExit) as e:
        g.run_gui()
    assert e.value.code not in (0, None)
    assert "python3-tk" in str(e.value.code) and "python3 -m daemon run" in str(e.value.code)


def test_no_display_prints_hint_and_exits_1(monkeypatch):
    tk = pytest.importorskip("tkinter")
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    if sys.platform in ("win32", "darwin"):
        pytest.skip("display is always available")
    monkeypatch.setattr(tk, "Tk", lambda *a, **k: (_ for _ in ()).throw(tk.TclError("no display name")))
    with pytest.raises(SystemExit) as e:
        g.run_gui()
    assert "no display" in str(e.value.code) and "python3 -m daemon run" in str(e.value.code)
