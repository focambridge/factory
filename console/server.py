#!/usr/bin/env python3
"""Factory console: a local web interface for the factory.

Start it from the factory folder:

    .venv/bin/python console/server.py

then open http://localhost:8765 (it opens automatically). It only listens on
this computer. Stop it with Ctrl+C (Ctrl+Z only pauses it, and a paused
console keeps the port busy).

If a console is already running (or paused), this says so and tells you what
to do. To stop the running one and start this one in its place:

    .venv/bin/python console/server.py --restart
"""
from __future__ import annotations

import argparse
import errno
import json
import os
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
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from console.backend import factory  # noqa: E402
from console.backend import previews  # noqa: E402
from console.backend.http import Handler  # noqa: E402

START = ".venv/bin/python console/server.py"


def _ask(port: int, path: str) -> dict | list | None:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=3) as r:
            return json.loads(r.read())
    except (urllib.error.URLError, OSError, ValueError):
        return None


def who_is_on(port: int) -> dict:
    """What holds the port: a factory console that answers, one that does not (paused), or another program."""
    config = _ask(port, "/api/config")
    if config is None:
        return {"answering": False, "console": None, "pid": None, "running": []}
    if not isinstance(config, dict) or "factory_root" not in config:
        return {"answering": True, "console": False, "pid": None, "running": []}
    jobs = _ask(port, "/api/jobs") or []
    return {"answering": True, "console": True, "pid": config.get("pid"), "factory_root": config.get("factory_root"),
            "restart_needed": config.get("restart_needed"),
            "running": [j.get("title") for j in jobs if isinstance(j, dict) and j.get("status") == "running"]}


def pids_on(port: int) -> list:
    """Processes listening on the port (needs lsof, which macOS has)."""
    lsof = shutil.which("lsof")
    if not lsof:
        return []
    out = subprocess.run([lsof, "-ti", f"tcp:{port}", "-sTCP:LISTEN"], capture_output=True, text=True).stdout
    return [int(x) for x in out.split() if x.isdigit() and int(x) != os.getpid()]


def port_free(host: str, port: int) -> bool:
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((host, port))
            return True
        except OSError:
            return False


def stop_old(pids: list, host: str, port: int) -> bool:
    """Stop the processes holding the port (a paused one too). True when the port is free."""
    for sig in (signal.SIGTERM, signal.SIGKILL):
        for pid in pids:
            try:
                os.kill(pid, sig)
                os.kill(pid, signal.SIGCONT)   # a paused (Ctrl+Z) process only acts on the signal once resumed
            except (ProcessLookupError, PermissionError):
                pass
        for _ in range(50):
            if port_free(host, port):
                return True
            time.sleep(0.1)
    return port_free(host, port)


def port_busy(args) -> bool:
    """The port is taken. Say what holds it and what to do; with --restart, stop the old console.
    True if the port is free now (so this console can start)."""
    port, url = args.port, f"http://localhost:{args.port}"
    start = START + (f" --port {port}" if port != 8765 else "")
    info = who_is_on(port)
    if info["answering"] and not info["console"]:
        print(f"Port {port} is used by another program, not the factory console, so it was left alone.\n"
              f"Start the console on another port instead:\n\n    {START} --port {port + 1}\n")
        return False
    if not args.restart:
        if info["answering"]:
            old = (" It is running older code than the factory folder has now, so restart it to use the new code."
                   if info.get("restart_needed") else "")
            print(f"The factory console is already running at {url}.{old}\n\n"
                  f"To use the one that is running, open {url} in your browser.\n"
                  f"To stop it and start this one in its place, run:\n\n    {start} --restart\n")
        else:
            print(f"Something is holding port {port} but not answering. It is probably a console that was paused "
                  "with Ctrl+Z (Ctrl+Z pauses a program; Ctrl+C stops it).\n\n"
                  f"To stop it and start this one in its place, run:\n\n    {start} --restart\n\n"
                  "Or, in the Terminal window where it was paused, type fg and press Ctrl+C.\n")
        return False
    if info["running"]:
        print(f"Not restarting: the running console is busy with {', '.join(info['running'])}.\n"
              f"Wait for it to finish (open {url}: its Activity page shows how long it usually takes), then run "
              f"this again:\n\n    {start} --restart\n")
        return False
    pids = [info["pid"]] if info.get("pid") else pids_on(port)
    if not pids:
        print(f"Could not find the program holding port {port}. In the Terminal window where the console runs, "
              f"press Ctrl+C (or type fg, then Ctrl+C), then run:\n\n    {start}\n")
        return False
    print(f"Stopping the console that holds port {port}...")
    if not stop_old(pids, args.host, port):
        print(f"It did not stop. Close the Terminal window it runs in, then run:\n\n    {start}\n")
        return False
    print("Stopped. Starting this one.")
    return True


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--host", default="127.0.0.1", help="default: this computer only")
    parser.add_argument("--no-browser", action="store_true", help="do not open a browser window")
    parser.add_argument("--restart", action="store_true",
                        help="stop a console that is already running (or paused) on the port, then start this one")
    args = parser.parse_args(argv)
    factory.config()
    try:
        server = ThreadingHTTPServer((args.host, args.port), Handler)
    except OSError as exc:
        if exc.errno != errno.EADDRINUSE:
            raise
        if not port_busy(args):
            return 1
        server = ThreadingHTTPServer((args.host, args.port), Handler)
    url = f"http://localhost:{args.port}"
    previews.OPEN_BROWSER = not args.no_browser
    left = previews.clean_leftovers()
    if left:
        print("Stopped apps an earlier console left running: " + ", ".join(left))
    print(f"Factory console running at {url}  (factory: {factory.FACTORY_ROOT})")
    print("Leave this window open while you use it. Press Ctrl+C to stop it (Ctrl+Z only pauses it).")
    if not args.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()

    def ask_to_stop(signum, frame):   # kill / --restart: stop like Ctrl+C, so the apps it started stop too
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, ask_to_stop)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        n = previews.stop_all("the console stopped")
        if n:
            print(f"Stopped {n} app{'s' if n != 1 else ''} it had started.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
