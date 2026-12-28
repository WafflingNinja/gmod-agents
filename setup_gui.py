#!/usr/bin/env python3
"""gmod-agents setup and launcher. Python 3.10+, tkinter only (no extra packages).

Finds Garry's Mod, installs the addon, picks the bots' brain, starts the daemon, launches the game and
puts the bots in. Settings are remembered in data/gui_settings.json (git-ignored).
"""
from __future__ import annotations

import json
import os
import platform
import queue
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from typing import NoReturn
from urllib.parse import quote, urlparse

import map_picker

ROOT = Path(__file__).resolve().parent
ADDON_SRC = ROOT / "addon" / "gmod_agents"
CONFIG = ROOT / "config" / "gmai.json"
SETTINGS = ROOT / "data" / "gui_settings.json"
DAEMON_INFO = ROOT / "data" / "daemon.json"  # written by the running daemon: {"pid", "url"}
TOKEN_FILE = ROOT / "data" / "token"
BACKUP_DIR = ROOT / "data" / "addon_backup"
KEYS_HINT = "~/.config/gmai/keys.env"
GMOD_APPID = "4000"
LOOPBACK = "127.0.0.1"
IS_WINDOWS = platform.system() == "Windows"
MAP_RE = re.compile(r"^[\w.-]+$", re.ASCII)
# the daemon is on this PC or the LAN: never send those calls through an http_proxy from the environment
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def config_port() -> int:
    try:
        port = json.loads(CONFIG.read_text(encoding="utf-8-sig"))["server"]["port"]
        return port if isinstance(port, int) and not isinstance(port, bool) and 0 < port < 65536 else 27099
    except (OSError, ValueError, KeyError, TypeError):
        return 27099


PORT = config_port()

# (label, provider name in config/gmai.json, what it needs)
BRAINS = [
    ("Mock: free, keyword-scripted, no AI", "mock", ""),
    ("As set in config/gmai.json", "config", "each bot uses its own provider and backups"),
    ("Claude Code CLI: Haiku, fast", "haiku_cli", "needs the `claude` CLI, logged in"),
    ("Claude Code CLI: Sonnet 5.6, smarter", "sonnet_cli", "needs the `claude` CLI, logged in; uses more of your limit"),
    ("OpenCode CLI: hy4 free model, slower", "hy4", "needs the `opencode` CLI; has a usage limit"),
    ("Groq API", "groq", f"needs GROQ_API_KEY in {KEYS_HINT}"),
    ("Gemini API", "gemini", f"needs GEMINI_API_KEY in {KEYS_HINT}"),
    ("DeepSeek API", "deepseek", f"needs DEEPSEEK_API_KEY in {KEYS_HINT}"),
    ("Local llama.cpp server", "local", "needs a server on 127.0.0.1:8080 (--jinja)"),
]
BRAIN_CLI = {"haiku_cli": "claude", "sonnet_cli": "claude", "hy4": "opencode"}
DEFAULTS = {"gmod": "", "host": LOOPBACK, "brain": "mock", "bots": ["alex"], "map": "gm_construct",
            "launch": True}

# ----------------------------------------------------------------------------- logic (no GUI)


def steam_roots() -> list[Path]:
    home = Path.home()
    if IS_WINDOWS:
        cands = [Path(os.environ.get(v, "C:/Program Files (x86)")) / "Steam" for v in ("PROGRAMFILES(X86)", "PROGRAMFILES")]
    elif platform.system() == "Darwin":
        cands = [home / "Library/Application Support/Steam"]
    else:
        cands = [home / ".local/share/Steam", home / ".steam/steam", home / ".var/app/com.valvesoftware.Steam/.local/share/Steam"]
    return [c for c in cands if c.exists()]


def library_paths(roots: list[Path]) -> list[Path]:
    libs = list(roots)
    for r in roots:
        vdf = r / "steamapps" / "libraryfolders.vdf"
        if vdf.exists():
            libs += [Path(p.replace("\\\\", "\\")) for p in re.findall(r'"path"\s+"([^"]+)"', vdf.read_text(encoding="utf-8", errors="ignore"))]
    return libs


def find_gmod(libs: list[Path] | None = None) -> str:
    """The GarrysMod folder in the Steam libraries; if several exist, one with our addon, then the last used."""
    found = [lib / "steamapps" / "common" / "GarrysMod" for lib in (library_paths(steam_roots()) if libs is None else libs)]
    found = [g for g in found if (g / "garrysmod").is_dir()]
    return str(max(found, key=lambda g: (addon_dir(str(g)).exists(), (g / "garrysmod").stat().st_mtime))) if found else ""


def addon_dir(gmod: str) -> Path:
    return Path(gmod) / "garrysmod" / "addons" / "gmod_agents"


def addon_state(gmod: str) -> str:
    d = addon_dir(gmod)
    if d.is_symlink():
        return "installed (link)" if d.exists() else "broken link"
    return "installed (copy)" if d.is_dir() else "not installed"


def require_gmod(gmod: str) -> None:
    if not gmod or not (Path(gmod) / "garrysmod").is_dir():
        raise ValueError(f"not a Garry's Mod folder (no garrysmod/ inside): {gmod!r}")


def install_addon(gmod: str) -> str:
    """Link the addon into GMod (copy on Windows or when linking fails). Returns a status line."""
    require_gmod(gmod)
    dest = addon_dir(gmod)
    if dest.is_symlink():
        dest.unlink()
    elif dest.exists():
        shutil.rmtree(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not IS_WINDOWS:
        try:
            dest.symlink_to(ADDON_SRC, target_is_directory=True)
            return "addon linked"
        except OSError:
            pass
    shutil.copytree(ADDON_SRC, dest)
    return "addon copied (run Install again after updating gmod-agents)"


def addon_version(folder: Path) -> str:
    try:
        m = re.search(r'GMAI\.VERSION = "([^"]+)"', (folder / "lua" / "gmai" / "sv_core.lua").read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return ""
    return m.group(1) if m else ""


def update_addon(gmod: str) -> str:
    """Install the addon if it is missing or a copy of another version. Returns a status line, '' if nothing to do."""
    dest = addon_dir(gmod)
    if addon_state(gmod) == "installed (link)":
        return ""
    if dest.is_dir() and not dest.is_symlink():
        if addon_version(dest) == addon_version(ADDON_SRC):
            return ""
        backup = BACKUP_DIR / time.strftime("%Y%m%d-%H%M%S")  # outside addons/, or GMod would load it too
        shutil.copytree(dest, backup)
        return f"{install_addon(gmod)}; the old copy is in {backup}"
    return install_addon(gmod)


def remove_addon(gmod: str) -> None:
    require_gmod(gmod)
    dest = addon_dir(gmod)
    if dest.is_symlink():
        dest.unlink()
    elif dest.is_dir():
        shutil.rmtree(dest)


def local_ips() -> list[str]:
    ips: list[str] = []
    try:
        out = subprocess.run(["ip", "-4", "-o", "addr"], capture_output=True, text=True, timeout=3).stdout
        ips += [ip for dev, ip in re.findall(r"^\d+: (\S+)\s+inet (\d+\.\d+\.\d+\.\d+)", out, re.M)
                if not dev.startswith(("docker", "br-", "veth", "virbr"))]  # containers/VMs, not reachable from GMod
    except (OSError, subprocess.SubprocessError):
        pass
    if not ips:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(("192.0.2.1", 9))  # no packet is sent, just picks the outgoing interface
                ips.append(s.getsockname()[0])
        except OSError:
            pass
    return [ip for ip in dict.fromkeys(ips) if not ip.startswith("127.")]


def is_vpn(ip: str) -> bool:
    a, b = (int(x) for x in ip.split(".")[:2])
    return a == 100 and 64 <= b <= 127


def uses_proton(gmod: str) -> bool:
    """GMod runs in Proton, which refuses Lua HTTP to 127.0.0.1."""
    p = Path(gmod)
    return platform.system() == "Linux" and len(p.parents) > 1 and (p.parents[1] / "compatdata" / GMOD_APPID).is_dir()


def game_file_host(gmod: str) -> str:
    """The daemon address the addon was last told to use."""
    try:
        url = (Path(gmod) / "garrysmod" / "data" / "gmai_daemon_url.txt").read_text(encoding="utf-8")
        return urlparse(url.strip()).hostname or ""
    except (OSError, ValueError):
        return ""


def pick_host(gmod: str, saved: str, ips: list[str]) -> str:
    """Best daemon address: the one already in use, the saved one, or one GMod can reach."""
    skip_loopback = uses_proton(gmod) and bool(ips)
    for host in (game_file_host(gmod), saved):
        if host in ips or (host == LOOPBACK and not skip_loopback):
            return host
    if not skip_loopback:
        return LOOPBACK
    return next((ip for ip in ips if is_vpn(ip)), ips[0])  # a VPN address is not open to the whole LAN


def host_label(ip: str) -> str:
    if ip == LOOPBACK:
        return f"{ip}  (this PC only, safest)"
    kind = "VPN/Tailscale" if is_vpn(ip) else "LAN"
    return f"{ip}  ({kind}, needed if GMod refuses 127.0.0.1)"


def write_game_files(gmod: str, host: str, token: str) -> None:
    """Tell the addon where the daemon is (and the shared secret when it is reachable from the network)."""
    data = Path(gmod) / "garrysmod" / "data"
    data.mkdir(parents=True, exist_ok=True)
    (data / "gmai_daemon_url.txt").write_text(f"http://{host}:{PORT}\n", encoding="utf-8")
    tok = data / "gmai_token.txt"
    if host == LOOPBACK:
        tok.unlink(missing_ok=True)
    else:
        tok.write_text(token + "\n", encoding="utf-8")
        _chmod_private(tok)


def _chmod_private(p: Path) -> None:
    try:
        p.chmod(0o600)
    except OSError:  # Windows / odd filesystems: best effort
        pass


def read_token() -> str:
    try:
        return TOKEN_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def ensure_token() -> str:
    """The shared secret. The prefix keeps GMod from reading it as a number. Call only while no daemon runs."""
    tok = read_token()
    if not tok.startswith("gmai_"):
        tok = "gmai_" + secrets.token_urlsafe(24)
        TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
        TOKEN_FILE.touch(mode=0o600)
        _chmod_private(TOKEN_FILE)
        TOKEN_FILE.write_text(tok + "\n", encoding="utf-8")
    return tok


def _command_line(pid: int) -> list[str]:
    proc = Path("/proc")
    if (proc / "self").exists():
        try:
            return (proc / str(pid) / "cmdline").read_bytes().decode("utf-8", "replace").split("\0")
        except OSError:
            return []
    if IS_WINDOWS:
        return []
    return subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True).stdout.split()


def _is_daemon(pid: int) -> bool:
    args = _command_line(pid)
    return any(args[i:i + 3] == ["-m", "daemon", "run"] for i in range(len(args)))


def running_daemon() -> tuple[int, str] | None:
    """(pid, url) of the daemon on this PC, also one started by an earlier window or a terminal."""
    try:
        info = json.loads(DAEMON_INFO.read_text(encoding="utf-8"))
        pid, url = info["pid"], str(info["url"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return (pid, url) if isinstance(pid, int) and pid > 1 and _is_daemon(pid) else None


def stop_pid(pid: int, timeout: float = 8) -> None:
    """Ask a daemon to stop (it saves bot memory), kill it if it does not."""
    end = time.monotonic() + timeout
    sig = signal.SIGINT
    while _is_daemon(pid):
        try:
            os.kill(pid, sig)
        except OSError:
            return
        while _is_daemon(pid) and time.monotonic() < end:
            time.sleep(0.1)
        sig, end = getattr(signal, "SIGKILL", signal.SIGTERM), time.monotonic() + 2


def game_running() -> bool:
    names = {"gmod", "gmod.exe", "hl2.exe", "hl2_linux"}
    for comm in Path("/proc").glob("[0-9]*/comm"):
        try:
            if comm.read_text(encoding="utf-8", errors="replace").strip().lower() in names:
                return True
        except OSError:
            pass
    return False


def install_icon(folders: list[Path] | None = None) -> list[Path]:
    """Create a start icon in the application menu and on the desktop (Linux)."""
    if folders is None:
        folders = [Path.home() / ".local/share/applications"]
        try:
            desk = subprocess.run(["xdg-user-dir", "DESKTOP"], capture_output=True, text=True, timeout=3).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            desk = ""
        if desk and Path(desk).is_dir() and Path(desk) != Path.home():
            folders.append(Path(desk))
    text = ("[Desktop Entry]\nType=Application\nName=GMod Agents\nComment=AI players for Garry's Mod\n"
            f'Exec="{sys.executable}" "{ROOT / "setup_gui.py"}"\nPath={ROOT}\nIcon=applications-games\n'
            "Terminal=false\nCategories=Game;\n")
    out = []
    for d in folders:
        d.mkdir(parents=True, exist_ok=True)
        p = d / "gmod-agents.desktop"
        p.write_text(text, encoding="utf-8")
        p.chmod(0o755)
        out.append(p)
    return out


def launch_options(game_map: str) -> str:
    if not MAP_RE.match(game_map):
        raise ValueError(f"invalid map name {game_map!r}: only letters, digits, _ . - allowed")
    return f"-allowlocalhttp -condebug +maxplayers 8 +map {game_map}"


def launch_gmod(game_map: str) -> None:
    opts = launch_options(game_map)
    steam = shutil.which("steam")
    if steam:
        subprocess.Popen([steam, "-applaunch", GMOD_APPID, *opts.split()], stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=not IS_WINDOWS)
    else:
        webbrowser.open(f"steam://run/{GMOD_APPID}//{quote(opts)}/")


def api(host: str, path: str, token: str, body: dict | None = None, timeout: float = 2.0) -> dict:
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-GMAI-Token"] = token
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(f"http://{host}:{PORT}{path}", data=data, headers=headers,
                                 method="GET" if body is None else "POST")
    with _OPENER.open(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def health(host: str, token: str, timeout: float = 2.0) -> dict | None:
    """The daemon's /v1/health, None if nothing answers. A 401 means a daemon is up but wants another token."""
    try:
        return api(host, "/v1/health", token, timeout=timeout)
    except urllib.error.HTTPError as e:
        return {"ok": True, "unauthorized": True} if e.code == 401 else None
    except (OSError, ValueError):
        return None


def read_bots() -> list[tuple[str, str]]:
    try:
        return [(b["id"], b.get("name", b["id"])) for b in json.loads(CONFIG.read_text(encoding="utf-8-sig"))["bots"]]
    except (OSError, KeyError, ValueError):
        return [("alex", "alex")]


def expected_brains(brain: str) -> dict[str, str]:
    """bot id -> provider name the daemon should report for this choice."""
    try:
        bots = json.loads(CONFIG.read_text(encoding="utf-8-sig"))["bots"]
        return {b["id"]: (b.get("provider", "mock") if brain == "config" else brain) for b in bots}
    except (OSError, KeyError, ValueError, TypeError):
        return {}


def load_settings() -> dict:
    try:
        return {**DEFAULTS, **json.loads(SETTINGS.read_text(encoding="utf-8"))}
    except (OSError, ValueError):
        return dict(DEFAULTS)


def save_settings(s: dict) -> None:
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS.write_text(json.dumps(s, indent=2), encoding="utf-8")
    _chmod_private(SETTINGS)


class Cancelled(Exception):
    pass


class Runner:
    """Owns the daemon process and the start sequence. Reports through `log`."""

    def __init__(self, log):
        self.log = log
        self.proc: subprocess.Popen | None = None
        self.busy = False
        self.cancel = threading.Event()
        self.thread: threading.Thread | None = None

    def start(self, s: dict) -> None:
        if self.busy:
            return
        self.busy = True
        self.cancel.clear()
        self.thread = threading.Thread(target=self._start, args=(s,), daemon=True)
        self.thread.start()

    def _check(self) -> None:
        if self.cancel.is_set():
            raise Cancelled()

    def _start(self, s: dict) -> None:
        host = s["host"]
        try:
            launch_options(s["map"])  # validates the map name
            require_gmod(s["gmod"])
            if host != LOOPBACK and host not in local_ips():
                raise RuntimeError(f"this PC does not have the address {host} right now (VPN or network off?). "
                                   "Turn it on, or pick another address in step 4.")
            updated = update_addon(s["gmod"])
            if updated:
                self.log(updated)
            token = self._ensure_daemon(s, host)
            self._check()
            self.log(f"daemon up on {host}:{PORT}")
            if game_running():
                self.log("Garry's Mod is already running, using it")
            elif s["launch"]:
                self.log(f"launching Garry's Mod on {s['map']} ...")
                launch_gmod(s["map"])
            else:
                self.log("now start Garry's Mod yourself: a multiplayer game with 2 or more player slots")
            self.log("waiting for the game to load and connect (can take a few minutes) ...")
            self._wait_connected(host, token)
            self._join_bots(host, token, s["bots"])
        except Cancelled:
            self.log("start cancelled")
        except Exception as e:  # shown to the user, not swallowed
            self.log(f"ERROR: {e}")
        finally:
            self.busy = False

    def _daemon_pid(self) -> int | None:
        """The daemon this window started, else one found through its info file."""
        if self.proc and self.proc.poll() is None:
            return self.proc.pid
        found = running_daemon()
        return found[0] if found else None

    def _stop_daemon(self, pid: int) -> None:
        if not (self.proc and self.proc.pid == pid):
            stop_pid(pid)
            return
        if IS_WINDOWS:
            self.proc.terminate()
        else:
            self.proc.send_signal(signal.SIGINT)  # lets the daemon save bot memory
        try:
            self.proc.wait(8)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(5)
        self.proc = None

    def _ensure_daemon(self, s: dict, host: str) -> str:
        """Reuse the running daemon if it fits, else (re)start it. Tells the addon where it is. Returns the token."""
        token = s["token"] if host != LOOPBACK else ""
        found, h = self._daemon_pid(), health(host, token)
        running = {} if h is None else {i: b.get("provider") for i, b in h.get("bots", {}).items()}
        want = expected_brains(s["brain"])
        if h is None:
            why = "it uses another address"
        elif h.get("unauthorized"):
            why = "it rejected our token"
        elif any(want.get(i, s["brain"]) != p for i, p in running.items()):
            why = f"it uses another brain ({', '.join(sorted(set(map(str, running.values()))))})"
        else:
            why = ""
        if why and found:
            self._preflight(s)  # do not take a working daemon down for one that cannot start
            self.log(f"restarting the daemon: {why}")
            self._stop_daemon(found)
        elif h is not None and h.get("unauthorized"):
            raise RuntimeError("a daemon is already running but rejected our token. Stop it where it was started.")
        elif why and h is not None:
            self.log(f"WARNING: cannot restart the running daemon although {why}. Stop it where it was started.")
        start = h is None or bool(why and found)
        if start and host != LOOPBACK:
            token = ensure_token()
        write_game_files(s["gmod"], host, token)
        if start:
            self._spawn_daemon(s, host, token)
        elif self.proc and self.proc.poll() is not None:
            self.proc = None  # ours is gone, another window's daemon is in use
        return token

    @staticmethod
    def _daemon_env(token: str) -> dict:
        # an icon starts us without the shell's PATH, but the claude/opencode CLIs often live in ~/.local/bin
        path = os.pathsep.join([os.environ.get("PATH", ""), str(Path.home() / ".local" / "bin")])
        return {**os.environ, "GMAI_TOKEN": token, "PATH": path}

    @staticmethod
    def _brain_args(s: dict) -> list[str]:
        return ["--config", str(CONFIG), *([] if s["brain"] == "config" else ["--force-provider", s["brain"]])]

    def _preflight(self, s: dict) -> None:
        env = self._daemon_env("")
        need = BRAIN_CLI.get(s["brain"])
        if need and not shutil.which(need, path=env["PATH"]):
            raise RuntimeError(f"the `{need}` program is not installed. Install it or pick another brain in step 2.")
        r = subprocess.run([sys.executable, "-m", "daemon", "check", *self._brain_args(s)], cwd=ROOT, env=env,
                           capture_output=True, text=True, timeout=20)
        if r.returncode == 0:
            return
        keys = sorted(set(re.findall(r"key env (\S+): MISSING", r.stdout)))
        if not keys:
            raise RuntimeError((r.stderr or r.stdout).strip()[-400:])
        msg = f"missing API key: add a line {keys[0]}=your-key to {KEYS_HINT}"
        if s["brain"] != "config":
            raise RuntimeError(msg + ", or pick another brain in step 2.")
        self.log(f"WARNING: {msg}. Bots that need it will use their backup, if they have one.")

    def _spawn_daemon(self, s: dict, host: str, token: str) -> None:
        self._preflight(s)
        (ROOT / "data").mkdir(exist_ok=True)
        cmd = [sys.executable, "-m", "daemon", "run", *self._brain_args(s),
               "--host", host, "--port", str(PORT), "--log-file", str(DAEMON_INFO.with_name("daemon.log"))]
        DAEMON_INFO.parent.mkdir(parents=True, exist_ok=True)
        with open(DAEMON_INFO.with_name("daemon.out"), "w", encoding="utf-8") as out:
            self.proc = subprocess.Popen(cmd, cwd=ROOT, env=self._daemon_env(token), stdout=out, stderr=subprocess.STDOUT,
                                         start_new_session=not IS_WINDOWS)
        for _ in range(40):
            self._check()
            if health(host, token) is not None:
                return
            if self.proc.poll() is not None:
                raise RuntimeError("daemon exited, see data/daemon.out")
            self.cancel.wait(0.25)
        raise RuntimeError("daemon did not come up, see data/daemon.out")

    def change_map(self, s: dict, game_map: str) -> None:
        """Change the map of the connected game. The daemon brings the bots back."""
        launch_options(game_map)  # validates the name
        host = s["host"]
        try:
            api(host, "/v1/control/command", s["token"] if host != LOOPBACK else "", {"command": "map", "args": [game_map]})
            self.log(f"changing the map to {game_map}, the bots come back when it has loaded")
        except (OSError, ValueError) as e:
            self.log(f"ERROR: could not change the map: {e}")

    def _wait_connected(self, host: str, token: str, timeout: float = 420) -> None:
        end = time.time() + timeout
        while time.time() < end:
            self._check()
            h = health(host, token)
            if h and h.get("unauthorized"):
                raise RuntimeError("the daemon rejected our token (started with a different GMAI_TOKEN?)")
            if h and h.get("gmod_connected"):
                return
            if self.proc is not None and self.proc.poll() is not None:
                raise RuntimeError("daemon exited, see data/daemon.out")
            self.cancel.wait(3)
        raise RuntimeError("Garry's Mod did not connect. Is a map loaded, with -allowlocalhttp in the launch options? "
                           "Type gmai_status in the game console to see why, or try another address in step 4.")

    def _join_bots(self, host: str, token: str, bots: list[str], timeout: float = 45) -> None:
        """Add the bots and wait until the game reports them."""
        h = health(host, token) or {}
        if (h.get("max_players") or 2) < 2:
            raise RuntimeError("the game is single player. Start a multiplayer game with 2 or more player slots.")
        if h.get("paused") or h.get("game_enabled") is False:
            self.log("bots were switched off (kill switch), switching them on")
            api(host, "/v1/control/command", token, {"command": "enable", "args": []})
            api(host, "/v1/control/pause", token, {"paused": False})
        missing = [b for b in bots if not h.get("bots", {}).get(b, {}).get("in_game")]
        for b in missing:
            api(host, "/v1/control/command", token, {"command": "add", "args": [b]})
        end = time.monotonic() + timeout
        while missing and time.monotonic() < end:
            self._check()
            self.cancel.wait(min(1.0, timeout))
            now = (health(host, token) or {}).get("bots", {})
            missing = [b for b in missing if not now.get(b, {}).get("in_game")]
        if missing:
            raise RuntimeError(f"{', '.join(missing)} did not join. The server may be full; type "
                               f"gmai_add {missing[0]} in the game console to see the reason.")
        self.log(f"READY: {', '.join(bots)} in the game. Say hi in chat!" if bots else "READY, but no bot is selected in step 3")

    def stop(self, s: dict) -> None:
        host, token = s["host"], (s["token"] if s["host"] != LOOPBACK else "")
        self.cancel.set()
        t = self.thread
        if t is not None and t is not threading.current_thread():
            t.join(10)  # the start thread sees `cancel` within a poll interval
        try:
            api(host, "/v1/control/command", token, {"command": "remove", "args": ["all"]})
            time.sleep(0.5)
        except (OSError, ValueError):
            pass
        pid = self._daemon_pid()
        if pid:
            self._stop_daemon(pid)
            self.log("daemon stopped")
        elif health(host, token) is not None:
            self.log("a daemon started elsewhere is still running (stop it in its own terminal)")
        else:
            self.log("nothing running")
        self.proc = None

    def status(self, s: dict) -> tuple[bool, bool, int]:
        host, token = s["host"], (s["token"] if s["host"] != LOOPBACK else "")
        h = health(host, token, timeout=1.5)
        if h is None:
            return False, False, 0
        return True, bool(h.get("gmod_connected")), sum(1 for b in h.get("bots", {}).values() if b.get("in_game"))


# ----------------------------------------------------------------------------- GUI

BG, CARD, FG, MUTED, ACCENT, BAD = "#12151a", "#1b2027", "#e6edf3", "#8b949e", "#3ddc84", "#ff6b6b"


def no_gui(reason: str) -> NoReturn:
    sys.exit(f"Cannot open the setup window: {reason}\n"
             "Without it, run the daemon directly: python3 -m daemon run  (see README.md, Quick start)")


def run_gui() -> None:
    try:
        import tkinter as tk
        from tkinter import filedialog, messagebox, ttk
    except ImportError:
        no_gui("tkinter is not installed (Debian/Ubuntu: sudo apt install python3-tk; Fedora: sudo dnf install python3-tkinter; "
               "Arch: sudo pacman -S tk).")

    s = load_settings()
    if not s["gmod"]:
        s["gmod"] = find_gmod()
    s.pop("token", None)  # 0.1.0 kept a second token here; data/token is the only one now
    hosts = [LOOPBACK, *local_ips()]
    s["host"] = pick_host(s["gmod"], s["host"], hosts[1:])

    try:
        root = tk.Tk()
    except tk.TclError as e:
        no_gui(f"no display available ({e}).")
    root.title("gmod-agents setup")
    root.configure(bg=BG)
    root.geometry(f"700x{min(960, root.winfo_screenheight() - 80)}")
    root.minsize(640, 760)

    st = ttk.Style(root)
    st.theme_use("clam")
    font, small = ("DejaVu Sans", 10), ("DejaVu Sans", 9)
    st.configure(".", background=BG, foreground=FG, font=font, borderwidth=0, focuscolor=BG)
    st.configure("Card.TFrame", background=CARD)
    st.configure("Card.TLabel", background=CARD, foreground=FG)
    st.configure("Muted.TLabel", background=CARD, foreground=MUTED, font=small)
    st.configure("Title.TLabel", background=BG, foreground=ACCENT, font=("DejaVu Sans", 20, "bold"))
    st.configure("Sub.TLabel", background=BG, foreground=MUTED)
    st.configure("H.TLabel", background=CARD, foreground=ACCENT, font=("DejaVu Sans", 10, "bold"))
    st.configure("TButton", background="#2a313b", foreground=FG, padding=(12, 7))
    st.map("TButton", background=[("active", "#353d49")])
    st.configure("Go.TButton", background=ACCENT, foreground="#08140d", font=("DejaVu Sans", 11, "bold"), padding=(16, 10))
    st.map("Go.TButton", background=[("active", "#59e89b"), ("disabled", "#2a4a39")])
    st.configure("Stop.TButton", background="#3a2226", foreground=BAD, padding=(16, 10))
    st.map("Stop.TButton", background=[("active", "#4a2a2f")])
    st.configure("TCheckbutton", background=CARD, foreground=FG)
    st.map("TCheckbutton", background=[("active", CARD)])
    st.configure("TRadiobutton", background=CARD, foreground=FG)
    st.map("TRadiobutton", background=[("active", CARD)])
    for w in ("TEntry", "TCombobox"):
        st.configure(w, fieldbackground="#0f1217", background="#0f1217", foreground=FG, insertcolor=FG, padding=6,
                     bordercolor="#2a313b", lightcolor="#2a313b", darkcolor="#2a313b", arrowcolor=ACCENT)
    st.map("TCombobox", fieldbackground=[("readonly", "#0f1217")], foreground=[("readonly", FG)],
           selectbackground=[("readonly", "#0f1217")], selectforeground=[("readonly", FG)])
    root.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
    root.option_add("*TCombobox*Listbox.selectForeground", "#08140d")
    root.option_add("*TCombobox*Listbox.background", "#0f1217")
    root.option_add("*TCombobox*Listbox.foreground", FG)

    logq: queue.Queue[str] = queue.Queue()
    statusq: queue.Queue[tuple[str, bool]] = queue.Queue()
    runner = Runner(logq.put)

    outer = ttk.Frame(root, padding=(22, 18))
    outer.pack(fill="both", expand=True)
    ttk.Label(outer, text="gmod-agents", style="Title.TLabel").pack(anchor="w")
    ttk.Label(outer, text="AI players for Garry's Mod. Four steps, then press Start.", style="Sub.TLabel").pack(anchor="w", pady=(0, 12))

    def card(title: str) -> ttk.Frame:
        f = ttk.Frame(outer, style="Card.TFrame", padding=(16, 12))
        f.pack(fill="x", pady=5)
        ttk.Label(f, text=title, style="H.TLabel").pack(anchor="w", pady=(0, 6))
        return f

    # 1 game folder + addon
    c = card("1  Garry's Mod")
    gmod_var = tk.StringVar(value=s["gmod"])
    row = ttk.Frame(c, style="Card.TFrame")
    row.pack(fill="x")
    ttk.Entry(row, textvariable=gmod_var).pack(side="left", fill="x", expand=True)
    addon_lbl = ttk.Label(c, style="Muted.TLabel")

    def refresh_addon(*_):
        g = gmod_var.get()
        ok = (Path(g) / "garrysmod").is_dir()
        addon_lbl.config(text=f"addon: {addon_state(g)}" if ok else "folder not found: pick the GarrysMod folder",
                         foreground=MUTED if ok else BAD)

    def browse():
        d = filedialog.askdirectory(title="Select the GarrysMod folder", initialdir=gmod_var.get() or str(Path.home()))
        if d:
            gmod_var.set(d)

    ttk.Button(row, text="Browse", command=browse).pack(side="left", padx=(8, 0))
    addon_lbl.pack(anchor="w", pady=(6, 0))
    row2 = ttk.Frame(c, style="Card.TFrame")
    row2.pack(fill="x", pady=(6, 0))

    def do_install():
        try:
            logq.put(install_addon(gmod_var.get()))
        except (OSError, ValueError) as e:
            messagebox.showerror("Install failed", str(e))
        refresh_addon()

    def do_remove():
        if messagebox.askyesno("Remove addon", "Remove the gmod-agents addon from Garry's Mod?"):
            try:
                remove_addon(gmod_var.get())
            except (OSError, ValueError) as e:
                messagebox.showerror("Remove failed", str(e))
                return
            logq.put("addon removed")
            refresh_addon()

    ttk.Button(row2, text="Install / update addon", command=do_install).pack(side="left")
    ttk.Button(row2, text="Remove", command=do_remove).pack(side="left", padx=8)
    gmod_var.trace_add("write", refresh_addon)

    # 2 brain
    c = card("2  Brain (what thinks for the bots)")
    brain_var = tk.StringVar(value=s["brain"])
    for label, name, need in BRAINS:
        r = ttk.Frame(c, style="Card.TFrame")
        r.pack(fill="x")
        ttk.Radiobutton(r, text=label, value=name, variable=brain_var).pack(side="left")
        if need:
            ttk.Label(r, text=need, style="Muted.TLabel").pack(side="left", padx=8)

    # 3 bots + map
    c = card("3  Bots and map")
    bot_vars = {}
    row = ttk.Frame(c, style="Card.TFrame")
    row.pack(fill="x")
    for bid, name in read_bots():
        v = tk.BooleanVar(value=bid in s["bots"])
        bot_vars[bid] = v
        ttk.Checkbutton(row, text=name, variable=v).pack(side="left", padx=(0, 14))
    row = ttk.Frame(c, style="Card.TFrame")
    row.pack(fill="x", pady=(8, 0))
    ttk.Label(row, text="Map", style="Card.TLabel").pack(side="left")
    map_var = tk.StringVar(value=s["map"])
    ttk.Label(row, textvariable=map_var, style="H.TLabel").pack(side="left", padx=8)
    mapq: queue.Queue[list] = queue.Queue()
    connected = [False]

    def picked(name: str) -> None:
        map_var.set(name)
        cur = collect()
        save(cur)
        if connected[0] and messagebox.askyesno("Change map", f"Garry's Mod is running. Change to {name} now?"):
            threading.Thread(target=runner.change_map, args=(cur, name), daemon=True).start()

    def choose_map() -> None:
        map_btn.state(["disabled"])  # until the list is ready
        folder = gmod_var.get().strip()

        def work() -> None:
            try:
                mapq.put(map_picker.find_maps(folder))
            except Exception as e:  # shown to the user, and the button must come back
                logq.put(f"ERROR: cannot list the maps: {e}")
                mapq.put([])
        threading.Thread(target=work, daemon=True).start()

    map_btn = ttk.Button(row, text="Choose map...", command=choose_map)
    map_btn.pack(side="left", padx=(0, 8))
    launch_var = tk.BooleanVar(value=s["launch"])
    ttk.Checkbutton(row, text="launch Garry's Mod for me", variable=launch_var).pack(side="left", padx=8)

    # 4 network
    c = card("4  Daemon address")
    labels = {host_label(h): h for h in hosts}
    host_var = tk.StringVar(value=host_label(s["host"]))
    ttk.Combobox(c, textvariable=host_var, values=list(labels), state="readonly").pack(fill="x")
    ttk.Label(c, text="Picked for you. Garry's Mod under Proton refuses 127.0.0.1, so another address of this PC is used, "
                      "protected by a secret that is shared with the addon automatically.", style="Muted.TLabel", wraplength=560, justify="left").pack(anchor="w", pady=(6, 0))

    # status + buttons
    status_lbl = ttk.Label(outer, text="", style="Sub.TLabel")
    status_lbl.pack(anchor="w", pady=(12, 4))
    btns = ttk.Frame(outer)
    btns.pack(fill="x")

    def collect() -> dict:
        return {"gmod": gmod_var.get().strip(), "host": labels.get(host_var.get(), LOOPBACK), "brain": brain_var.get(),
                "bots": [b for b, v in bot_vars.items() if v.get()], "map": map_var.get().strip() or "gm_construct",
                "launch": launch_var.get(), "token": read_token()}

    def save(cur: dict) -> None:
        save_settings({k: v for k, v in cur.items() if k != "token"})

    def start():
        cur = collect()
        save(cur)
        runner.start(cur)

    def stop():
        threading.Thread(target=runner.stop, args=(collect(),), daemon=True).start()

    def copy_opts():
        try:
            opts = launch_options(map_var.get().strip() or "gm_construct")
        except ValueError as e:
            messagebox.showerror("Invalid map", str(e))
            return
        root.clipboard_clear()
        root.clipboard_append(opts)
        logq.put("launch options copied: paste them in Steam > Garry's Mod > Properties > Launch Options")

    start_btn = ttk.Button(btns, text="Start", style="Go.TButton", command=start)
    start_btn.pack(side="left")
    ttk.Button(btns, text="Stop", style="Stop.TButton", command=stop).pack(side="left", padx=8)
    ttk.Button(btns, text="Copy launch options", command=copy_opts).pack(side="right")

    logbox = tk.Text(outer, height=8, bg="#0f1217", fg=MUTED, relief="flat", font=("DejaVu Sans Mono", 9), padx=10, pady=8,
                     state="disabled", wrap="word", highlightthickness=0)
    logbox.pack(fill="both", expand=True, pady=(12, 0))
    logbox.tag_config("bad", foreground=BAD)
    logbox.tag_config("good", foreground=ACCENT)

    def pump():
        while not logq.empty():
            logbox.config(state="normal")
            line = logq.get()
            tag = "bad" if line.startswith(("ERROR", "WARNING")) else "good" if line.startswith("READY") else ""
            logbox.insert("end", time.strftime("%H:%M:%S  ") + line + "\n", tag)
            logbox.see("end")
            logbox.config(state="disabled")
        while not statusq.empty():
            txt, good = statusq.get()
            status_lbl.config(text=txt, foreground=ACCENT if good else MUTED)
            connected[0] = good
        while not mapq.empty():
            maps = mapq.get()
            map_btn.state(["!disabled"])
            map_picker.open_picker(root, maps, map_var.get(), picked,
                                   {"bg": BG, "card": CARD, "fg": FG, "muted": MUTED, "accent": ACCENT})
        start_btn.state(["disabled"] if runner.busy else ["!disabled"])
        root.after(150, pump)

    def poll():
        cur = collect()  # Tk variables are read here on the main thread; the worker only gets plain data

        def work():
            up, conn, n = runner.status(cur)
            txt = f"daemon: {'running' if up else 'stopped'}    game: {'connected' if conn else 'not connected'}    bots in game: {n}"
            statusq.put((txt, up and conn))
        threading.Thread(target=work, daemon=True).start()
        root.after(2500, poll)

    def on_close():
        cur = collect()
        if running_daemon() or (runner.proc and runner.proc.poll() is None):
            stop_it = messagebox.askyesnocancel("Close", "The bots are still running.\n\nYes: stop them and close.\n"
                                                "No: close this window, the bots keep playing.")
            if stop_it is None:
                return
            if stop_it:
                root.withdraw()
                runner.stop(cur)
        save(cur)
        runner.cancel.set()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)
    refresh_addon()
    pump()
    poll()
    logq.put("Pick a brain and press Start." if (Path(gmod_var.get()) / "garrysmod").is_dir()
             else "Garry's Mod folder not found automatically: use Browse.")
    root.mainloop()


if __name__ == "__main__":
    if sys.argv[1:] == ["--install-icon"]:
        print("created", *install_icon(), sep="\n  ")
    elif len(sys.argv) > 1:
        sys.exit("usage: python3 setup_gui.py [--install-icon]")
    else:
        run_gui()
