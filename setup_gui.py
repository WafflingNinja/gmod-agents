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
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent
ADDON_SRC = ROOT / "addon" / "gmod_agents"
CONFIG = ROOT / "config" / "gmai.json"
SETTINGS = ROOT / "data" / "gui_settings.json"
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
    ("Claude Code CLI: Haiku, fast", "haiku_cli", "needs the `claude` CLI, logged in"),
    ("OpenCode CLI: hy4 free model, slower", "hy4", "needs the `opencode` CLI"),
    ("DeepSeek API", "deepseek", "needs env var DEEPSEEK_API_KEY"),
    ("Local llama.cpp server", "local", "needs a server on 127.0.0.1:8080 (--jinja)"),
]
DEFAULTS = {"gmod": "", "host": LOOPBACK, "brain": "mock", "bots": ["alex"], "map": "gm_construct",
            "launch": True, "token": ""}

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
    """The GarrysMod folder in the Steam libraries; if several exist, the most recently used one."""
    found = [lib / "steamapps" / "common" / "GarrysMod" for lib in (library_paths(steam_roots()) if libs is None else libs)]
    found = [g for g in found if (g / "garrysmod").is_dir()]
    return str(max(found, key=lambda g: (g / "garrysmod").stat().st_mtime)) if found else ""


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
        ips += re.findall(r"inet (\d+\.\d+\.\d+\.\d+)", out)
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


def host_label(ip: str) -> str:
    if ip == LOOPBACK:
        return f"{ip}  (this PC only, safest)"
    a, b = (int(x) for x in ip.split(".")[:2])
    kind = "VPN/Tailscale" if (a == 100 and 64 <= b <= 127) else "LAN"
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


def load_settings() -> dict:
    try:
        return {**DEFAULTS, **json.loads(SETTINGS.read_text(encoding="utf-8"))}
    except (OSError, ValueError):
        return dict(DEFAULTS)


def save_settings(s: dict) -> None:
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS.write_text(json.dumps(s, indent=2), encoding="utf-8")
    _chmod_private(SETTINGS)  # holds the shared token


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
        host, token = s["host"], (s["token"] if s["host"] != LOOPBACK else "")
        try:
            launch_options(s["map"])  # validates the map name
            require_gmod(s["gmod"])
            if addon_state(s["gmod"]) in ("not installed", "broken link"):
                self.log(install_addon(s["gmod"]))
            write_game_files(s["gmod"], host, s["token"])
            h = health(host, token)
            if h is None:
                self._spawn_daemon(s, host, token)
            elif h.get("unauthorized"):
                self.log("a daemon is already running but rejected our token (started with a different GMAI_TOKEN?)")
            else:
                running = {b.get("provider") for b in h.get("bots", {}).values()}
                if running and running != {s["brain"]}:
                    self.log(f"WARNING: the running daemon uses brain {', '.join(sorted(map(str, running)))}, "
                             f"not {s['brain']}. Stop it first to switch.")
            self._check()
            self.log(f"daemon up on {host}:{PORT}")
            if s["launch"]:
                self.log(f"launching Garry's Mod on {s['map']} ...")
                launch_gmod(s["map"])
            self.log("waiting for GMod to load and connect (can take a minute or two) ...")
            self._wait_connected(host, token)
            for bot in s["bots"]:
                self._check()
                api(host, "/v1/control/command", token, {"command": "add", "args": [bot]})
            self.log(f"bots joined: {', '.join(s['bots']) or 'none selected'}")
        except Cancelled:
            self.log("start cancelled")
        except Exception as e:  # shown to the user, not swallowed
            self.log(f"ERROR: {e}")
        finally:
            self.busy = False

    def _spawn_daemon(self, s: dict, host: str, token: str) -> None:
        if s["brain"] == "deepseek" and not os.environ.get("DEEPSEEK_API_KEY"):
            raise RuntimeError("DEEPSEEK_API_KEY is not set in the environment this GUI was started from")
        (ROOT / "data").mkdir(exist_ok=True)
        env = {**os.environ, "GMAI_TOKEN": token}
        cmd = [sys.executable, "-m", "daemon", "run", "--config", str(CONFIG), "--force-provider", s["brain"],
               "--host", host, "--port", str(PORT), "--log-file", str(ROOT / "data" / "daemon.log")]
        with open(ROOT / "data" / "daemon.out", "w", encoding="utf-8") as out:
            self.proc = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=out, stderr=subprocess.STDOUT)
        for _ in range(40):
            self._check()
            if health(host, token) is not None:
                return
            if self.proc.poll() is not None:
                raise RuntimeError("daemon exited, see data/daemon.out")
            self.cancel.wait(0.25)
        raise RuntimeError("daemon did not come up, see data/daemon.out")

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
        raise RuntimeError("GMod did not connect in time (is -allowlocalhttp set? see docs/TROUBLESHOOTING.md)")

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
        if self.proc and self.proc.poll() is None:
            if IS_WINDOWS:
                self.proc.terminate()
            else:
                self.proc.send_signal(signal.SIGINT)  # lets the daemon save bot memory
            try:
                self.proc.wait(8)
            except subprocess.TimeoutExpired:
                self.proc.kill()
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
    if not s["token"]:
        s["token"] = secrets.token_urlsafe(24)

    try:
        root = tk.Tk()
    except tk.TclError as e:
        no_gui(f"no display available ({e}).")
    root.title("gmod-agents setup")
    root.configure(bg=BG)
    root.geometry("660x800")
    root.minsize(600, 700)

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
    ttk.Entry(row, textvariable=map_var, width=24).pack(side="left", padx=8)
    launch_var = tk.BooleanVar(value=s["launch"])
    ttk.Checkbutton(row, text="launch Garry's Mod for me", variable=launch_var).pack(side="left", padx=8)

    # 4 network
    c = card("4  Daemon address")
    hosts = [LOOPBACK, *local_ips()]
    labels = {host_label(h): h for h in hosts}
    host_var = tk.StringVar(value=host_label(s["host"] if s["host"] in hosts else LOOPBACK))
    ttk.Combobox(c, textvariable=host_var, values=list(labels), state="readonly").pack(fill="x")
    ttk.Label(c, text="Under Proton GMod may refuse 127.0.0.1. Then pick another address: a secret is generated and shared "
                      "with the addon automatically.", style="Muted.TLabel", wraplength=560, justify="left").pack(anchor="w", pady=(6, 0))

    # status + buttons
    status_lbl = ttk.Label(outer, text="", style="Sub.TLabel")
    status_lbl.pack(anchor="w", pady=(12, 4))
    btns = ttk.Frame(outer)
    btns.pack(fill="x")

    def collect() -> dict:
        return {"gmod": gmod_var.get().strip(), "host": labels.get(host_var.get(), LOOPBACK), "brain": brain_var.get(),
                "bots": [b for b, v in bot_vars.items() if v.get()], "map": map_var.get().strip() or "gm_construct",
                "launch": launch_var.get(), "token": s["token"]}

    def start():
        cur = collect()
        save_settings(cur)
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

    def pump():
        while not logq.empty():
            logbox.config(state="normal")
            logbox.insert("end", time.strftime("%H:%M:%S  ") + logq.get() + "\n")
            logbox.see("end")
            logbox.config(state="disabled")
        while not statusq.empty():
            txt, good = statusq.get()
            status_lbl.config(text=txt, foreground=ACCENT if good else MUTED)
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
        save_settings(collect())
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)
    refresh_addon()
    pump()
    poll()
    logq.put("ready. Pick your brain and press Start." if (Path(gmod_var.get()) / "garrysmod").is_dir()
             else "Garry's Mod folder not found automatically: use Browse.")
    root.mainloop()


if __name__ == "__main__":
    run_gui()
