"""Command-line entry point.

    notracktunes            start and open the app in your browser
    notracktunes serve      start without opening a browser (Docker, services)
    notracktunes scan       scan library folders and update the index
    notracktunes config     print the effective configuration
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
import threading
import webbrowser
from pathlib import Path

from .config import ConfigError, default_config_path, load_config


async def _run_all(servers) -> None:
    """Run the listeners together; when one stops (Ctrl+C, restart), stop the others."""
    tasks = [asyncio.create_task(s.serve()) for s in servers]
    await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    for s in servers:
        s.should_exit = True
    await asyncio.gather(*tasks, return_exceptions=True)


# Set by the desktop app to stop an engine running in a background thread.
_stop = threading.Event()
_running: dict = {}


def stop_engine() -> None:
    _stop.set()
    for srv in _running.get("servers", []):
        srv.should_exit = True


def _serve(config_path: Path, open_browser: bool) -> int:
    import uvicorn

    from .api import create_app

    first = True
    while True:  # loop so the Settings page can restart the engine with a new config
        try:
            cfg = load_config(config_path)
        except ConfigError as e:
            print(f"Configuration error: {e}", file=sys.stderr)
            return 2
        restart = threading.Event()
        holder: dict = {}

        def request_restart():
            restart.set()
            for srv in holder["servers"]:
                srv.should_exit = True

        app = create_app(cfg, settings_path=config_path, request_restart=request_restart)
        # With https_port the main listener stays as configured and an extra HTTPS listener serves
        # other devices; without it, tls_cert/tls_key turn the main listener itself into HTTPS.
        tls = {"ssl_certfile": str(cfg.tls_cert), "ssl_keyfile": str(cfg.tls_key)} if cfg.tls_cert else {}
        main_tls = tls if cfg.https_port is None else {}
        servers = [uvicorn.Server(uvicorn.Config(app, host=cfg.host, port=cfg.port, log_level="info",
                                                 server_header=False, proxy_headers=False, timeout_graceful_shutdown=2, **main_tls))]
        if cfg.https_port is not None:
            servers.append(uvicorn.Server(uvicorn.Config(app, host=cfg.https_host, port=cfg.https_port,
                                                         log_level="info", server_header=False, proxy_headers=False, timeout_graceful_shutdown=2,
                                                         lifespan="off", **tls)))
        holder["servers"] = servers
        _running["servers"] = servers
        _running["port"] = cfg.port

        scheme = "https" if main_tls else "http"
        host = "127.0.0.1" if cfg.host in ("0.0.0.0", "::") else cfg.host
        url = f"{scheme}://{host}:{cfg.port}/"
        on = [k for k, v in vars(cfg.features).items() if v]
        print(f"NoTrackTunes running at {url}")
        if cfg.https_port is not None:
            print(f"Encrypted access for your other devices on port {cfg.https_port} (pair them in ⚙ Settings)")
        print(f"Optional features: {', '.join(on) if on else 'none (offline mode)'}  "
              "(change them in the app under ⚙ Settings)", flush=True)
        if not cfg.is_loopback and not main_tls:
            print("WARNING: reachable from other devices without TLS. Fine inside a VPN/home network; "
                  "otherwise turn on encrypted access in ⚙ Settings (see README).", flush=True)
        if first and open_browser:
            threading.Timer(1.0, webbrowser.open, args=(url,)).start()
        first = False

        asyncio.run(_run_all(servers))
        if not restart.is_set() or _stop.is_set():
            return 0
        print("Restarting with new settings…", flush=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="notracktunes", description="Privacy-first local music player.")
    parser.add_argument("--config", help="Path to config.toml (default: %(default)s)", default=None)
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("serve", help="Run without opening a browser")
    sub.add_parser("desktop", help="Open NoTrackTunes in its own window (needs the 'desktop' extra)")
    sub.add_parser("scan", help="Scan library folders and update the index")
    sub.add_parser("config", help="Print the effective configuration")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    import os
    config_path = Path(os.environ.get("NTT_CONFIG") or args.config or default_config_path()).expanduser()

    if args.cmd == "desktop":
        from .desktop import run_desktop
        return run_desktop(config_path)
    if args.cmd in (None, "serve"):
        return _serve(config_path, open_browser=args.cmd is None)

    try:
        cfg = load_config(config_path)
    except ConfigError as e:
        print(f"Configuration error: {e}", file=sys.stderr)
        return 2

    if args.cmd == "config":
        print(f"config file : {config_path}")
        print(f"library     : {', '.join(map(str, cfg.library_paths)) or '(none configured)'}")
        print(f"data dir    : {cfg.data_dir}")
        print(f"listen      : {cfg.host}:{cfg.port}  auth={'token' if cfg.api_token else 'none (loopback only)'}")
        print(f"features    : {', '.join(f'{k}={v}' for k, v in vars(cfg.features).items())}")
        print(f"listenbrainz: user={cfg.listenbrainz_user or '(none)'} "
              f"token={'set' if cfg.listenbrainz_token else 'not set'}")
        return 0

    from .db import Database
    from .scanner import scan_library
    print(vars(scan_library(Database(cfg.db_path), cfg.library_paths)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
