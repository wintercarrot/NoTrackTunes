"""NoTrackTunes in its own window (Windows, Linux, and macOS without the Swift app).

Uses pywebview (the system's web engine: WebView2 on Windows, WebKitGTK/Qt on Linux, WebKit on
macOS). If an engine is already running on the configured port, the window just opens it;
otherwise the engine runs inside this process and stops when the window is closed.
"""

from __future__ import annotations

import json
import sys
import threading
import time
import urllib.request
from pathlib import Path

from .config import ConfigError, load_config


def _running(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=1.5) as r:
            return "version" in json.loads(r.read(4096))
    except Exception:
        return False


def run_desktop(config_path: Path) -> int:
    try:
        import webview
    except ImportError:
        print("The desktop window needs pywebview: install with  uv tool install 'notracktunes[desktop]'",
              file=sys.stderr)
        return 2
    try:
        cfg = load_config(config_path)
    except ConfigError as e:
        print(f"Configuration error: {e}", file=sys.stderr)
        return 2

    from . import __main__ as cli
    started = None
    if not _running(cfg.port):
        started = threading.Thread(target=cli._serve, args=(config_path, False), daemon=True, name="engine")
        started.start()
        for _ in range(80):
            if _running(cfg.port):
                break
            if not started.is_alive():
                print("The engine didn't start (see the messages above).", file=sys.stderr)
                return 1
            time.sleep(0.25)

    url = f"http://127.0.0.1:{cfg.port}/?shell=desktop"   # the page says "this computer", uses the app layout
    webview.settings["ALLOW_DOWNLOADS"] = True          # backups
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
    webview.create_window("NoTrackTunes", url, width=1200, height=780, min_size=(720, 480), text_select=True)
    icon = Path(__file__).parent / "web" / "icon.png"      # window/taskbar icon on Linux (Windows uses the .exe icon)
    webview.start(private_mode=False, user_agent=None,     # keeps the login between starts
                  **({"icon": str(icon)} if icon.exists() else {}))
    if started is not None:
        cli.stop_engine()
        started.join(timeout=8)
    return 0
