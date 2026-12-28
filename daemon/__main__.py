"""CLI: python -m daemon {run,check,mcp} ..."""

from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import sys
import threading
from pathlib import Path

from .config import ConfigError, load_config


KEYS_FILE = Path.home() / ".config" / "gmai" / "keys.env"
DATA_DIR = Path(__file__).resolve().parent.parent / "data"
INFO_NAME = "daemon.json"  # where the running daemon is: lets setup_gui, ctl and mcp find it
DEFAULT_URL = "http://127.0.0.1:27099"


def _write_info(path: Path, host: str, port: int) -> None:
    host = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"pid": os.getpid(), "url": f"http://{f'[{host}]' if ':' in host else host}:{port}"}),
                    encoding="utf-8")


def _remove_info(path: Path) -> None:
    try:
        if json.loads(path.read_text(encoding="utf-8")).get("pid") == os.getpid():
            path.unlink()
    except (OSError, ValueError, AttributeError):
        pass


def _find_daemon(args) -> tuple[str, str | None]:
    """(url, token) for ctl/mcp: what was asked for, else the daemon that is running now."""
    token = os.environ.get(args.token_env) if args.token_env else None
    if args.url:
        return args.url, token
    try:
        url = json.loads((DATA_DIR / INFO_NAME).read_text(encoding="utf-8"))["url"]
        token = token or (DATA_DIR / "token").read_text(encoding="utf-8").strip() or None
    except FileNotFoundError as e:
        if Path(e.filename).name == INFO_NAME:
            url = DEFAULT_URL
    except (OSError, ValueError, KeyError, TypeError):
        url = DEFAULT_URL
    return url, token


def _load_keys_file() -> None:
    """Load ~/.config/gmai/keys.env into os.environ so provider api_key_env vars resolve.

    Vars already set in the environment win; nothing from the file is ever logged.
    """
    if not KEYS_FILE.is_file():
        return
    for line in KEYS_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        k = k.strip()
        if k and k not in os.environ:
            os.environ[k] = v.strip()


def _run(args) -> int:
    from .server import Daemon, serve

    _load_keys_file()
    cfg = load_config(args.config, force_provider=args.force_provider)
    daemon = Daemon(cfg, seed=args.seed)
    bind = (args.host or cfg.host, args.port or cfg.port)
    try:
        httpd = serve(daemon, *bind)
    except OSError as e:
        print(f"cannot listen on {bind[0]}:{bind[1]}: {e} (is another daemon already running? try --port)",
              file=sys.stderr)
        return 2
    host, port = httpd.server_address[:2]
    logging.info("gmai daemon on http://%s:%s  bots=%s", host, port,
                 ", ".join(f"{b.id}({b.provider.name})" for b in cfg.bots))
    if host not in ("127.0.0.1", "::1"):
        logging.warning("listening on %s - not just localhost. Set server.token_env!", host)
    info = cfg.data_dir / INFO_NAME
    _write_info(info, host, port)
    daemon.start()
    stop = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    while not stop.wait(0.5):  # a bare wait() is not interruptible by Ctrl+C on Windows
        pass
    logging.info("shutting down")
    httpd.shutdown()
    httpd.server_close()
    daemon.stop()
    _remove_info(info)
    return 0


def _check(args) -> int:
    _load_keys_file()
    cfg = load_config(args.config, force_provider=args.force_provider)
    bad = 0
    print(f"config OK: {len(cfg.bots)} bots, listen {cfg.host}:{cfg.port}, data_dir {cfg.data_dir}")
    for b in cfg.bots:
        p = b.provider
        key = ""
        if p.api_key_env:
            ok = bool(os.environ.get(p.api_key_env))
            bad += not ok
            key = f" key env {p.api_key_env}: {'set' if ok else 'MISSING'}"
        print(f"  {b.id:12} name={b.name!r:18} provider={p.name} ({p.type}{' ' + p.model if p.model else ''}){key}")
    return 1 if bad else 0


def _kv(items: list) -> dict:
    out = {}
    for it in items:
        k, sep, v = it.partition("=")
        if not sep:
            raise SystemExit(f"expected key=value, got {it!r}")
        if v in ("true", "false"):
            out[k] = v == "true"
        else:
            try:
                out[k] = float(v) if "." in v else int(v)
            except ValueError:
                out[k] = v
    return out


def _ctl(args) -> int:
    """Talk to a running daemon (testing / scripting helper)."""
    import urllib.error
    import urllib.request

    url, tok = _find_daemon(args)
    base = url.rstrip("/")
    what, rest = args.what, args.rest
    if what == "health":
        method, path, body = "GET", "/v1/health", None
    elif what == "cmd" and rest:
        method, path, body = "POST", "/v1/control/command", {"command": rest[0], "args": rest[1:]}
    elif what == "act" and len(rest) >= 2:
        method, path, body = "POST", f"/v1/control/{rest[0]}/act", {"tool": rest[1], "args": _kv(rest[2:])}
    elif what == "state" and rest:
        method, path, body = "GET", f"/v1/control/{rest[0]}/state", None
    elif what == "pause" and rest and rest[0] in ("on", "off"):
        method, path, body = "POST", "/v1/control/pause", {"paused": rest[0] == "on"}
    else:
        print("usage: ctl health | cmd <command> [args..] | act <bot> <tool> [k=v..] | state <bot> | pause on|off")
        return 2
    headers = {"Content-Type": "application/json"}
    if tok:
        headers["X-GMAI-Token"] = tok
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # LAN/loopback: never via http_proxy
        with opener.open(req, timeout=10) as r:
            out = json.loads(r.read())
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            out = json.loads(raw or b"{}")
        except ValueError:
            print(f"HTTP {e.code}: {raw.decode('utf-8', 'replace')}")
            return 1
    except OSError as e:
        print(f"daemon unreachable at {base}: {e}")
        return 1
    if what == "state" and out.get("ok"):
        print(out["summary"])
    else:
        print(json.dumps(out, indent=2))
    return 0 if out.get("ok") else 1


def _mcp(args) -> int:
    from .mcp_server import MCPServer

    url, token = _find_daemon(args)
    MCPServer(args.bot, url, token).serve()
    return 0


def main(argv=None) -> int:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("-v", "--verbose", action="store_true", help="debug logging (prints every prompt)")
    common.add_argument("--log-file", help="also append logs to this file")
    ap = argparse.ArgumentParser(prog="python -m daemon", description="gmod-agents LLM daemon")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("run", "check"):
        sp = sub.add_parser(name, parents=[common])
        sp.add_argument("--config", default="config/gmai.json")
        sp.add_argument("--force-provider", help="use this provider for every bot (e.g. mock)")
        if name == "run":
            sp.add_argument("--host", help="listen address, overrides config (e.g. a LAN/VPN address when GMod blocks loopback)")
            sp.add_argument("--port", type=int)
            sp.add_argument("--seed", type=int, help="seed RNGs (reproducible mock runs)")
    mp = sub.add_parser("mcp", parents=[common], help="MCP stdio server driving one bot through a running daemon")
    mp.add_argument("--bot", required=True)
    mp.add_argument("--url", help="default: the daemon that is running on this PC")
    mp.add_argument("--token-env", help="env var NAME holding the daemon token")
    cp = sub.add_parser("ctl", parents=[common], help="talk to a running daemon: health | cmd | act | state | pause")
    cp.add_argument("what")
    cp.add_argument("rest", nargs="*")
    cp.add_argument("--url", help="default: the daemon that is running on this PC")
    cp.add_argument("--token-env", default="GMAI_TOKEN", help="env var NAME holding the daemon token")
    args = ap.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )
    if args.log_file:
        Path(args.log_file).parent.mkdir(parents=True, exist_ok=True)
        fh = logging.FileHandler(args.log_file, encoding="utf-8")
        fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        logging.getLogger().addHandler(fh)
    try:
        return {"run": _run, "check": _check, "mcp": _mcp, "ctl": _ctl}[args.cmd](args)
    except ConfigError as e:
        print(f"config error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
