"""Run the web app: ``python -m implicated.web`` (or ``implicated``), with ``--host H``,
``--port P``, ``--open`` (the browser too) or ``--reload``."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import socket
import sys
import threading
import time
import urllib.request
import webbrowser
from collections.abc import Callable
from http.client import HTTPException

import uvicorn

from implicated.web import create_app
from implicated.web.security import ALLOWED_HOSTS_ENV, HOST_ENV, WILDCARD_BINDS
from implicated.web.shutdown import SERVER_PID

WAIT_FOR_SERVER_S = 60  # how long --open waits for the server before giving up


def local_host(host: str) -> str:
    """The host to reach the app at from this computer: itself when bound to every address."""
    host = host.strip("[]")
    return {"0.0.0.0": "127.0.0.1", "": "127.0.0.1", "::": "::1"}.get(host, host)


def browser_url(host: str, port: int) -> str:
    """The address to open the app at in a browser."""
    host = local_host(host)
    return f"http://{f'[{host}]' if ':' in host else host}:{port}"


def answers(host: str, port: int) -> bool:
    """Whether a program answers at this host and port."""
    try:
        with socket.create_connection((local_host(host), port), timeout=1):
            return True
    except OSError:
        return False


def port_owner(host: str, port: int) -> str | None:
    """Who answers at this host and port: ``None`` if nobody (the port is free),
    ``"implicated"`` if an implicated (its API is titled so), else ``"other"``."""
    if not answers(host, port):
        return None
    try:
        with urllib.request.urlopen(f"{browser_url(host, port)}/openapi.json", timeout=5) as res:
            title = json.load(res).get("info", {}).get("title")
    except (OSError, ValueError, AttributeError, HTTPException):  # not a web server, or not ours
        return "other"
    return "implicated" if title == "implicated" else "other"


def open_when_up(
    url: str, is_up: Callable[[], bool], timeout: float = WAIT_FOR_SERVER_S
) -> threading.Thread:
    """Open ``url`` in the default browser once the server is up, from a thread: the server
    runs meanwhile."""

    def wait_and_open() -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if is_up():
                webbrowser.open(url)
                return
            time.sleep(0.2)

    thread = threading.Thread(target=wait_and_open, name="open-browser", daemon=True)
    thread.start()
    return thread


def serve(host: str, port: int) -> None:
    """Run the app until the exit button or Ctrl+C. The button asks the server itself to stop:
    on Windows a signal would end the process on the spot, open requests included."""
    app = create_app()
    server = uvicorn.Server(uvicorn.Config(app, host=host, port=port))

    def stop() -> None:
        server.should_exit = True

    app.state.stop = stop
    try:
        server.run()
    except KeyboardInterrupt:  # Ctrl+C, after uvicorn has closed everything
        return
    if not server.started:
        sys.exit(3)  # as uvicorn.run does, e.g. when the port is taken


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="implicated", description="Run the implicated web app.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--reload", action="store_true", help="restart when the code changes")
    parser.add_argument("--open", action="store_true", help="open implicated in the browser")
    args = parser.parse_args(argv)

    url = browser_url(args.host, args.port)
    owner = port_owner(args.host, args.port)
    if owner == "implicated":
        print(f"implicated is already running at {url}")
        if args.open:
            webbrowser.open(url)
        return
    if owner == "other":
        raise SystemExit(
            f"implicated did not start: another program is using port {args.port}.\n"
            f"Start implicated on another one, e.g. with --port {args.port + 100}."
        )

    os.environ[HOST_ENV] = args.host  # a name the app answers to
    if args.host in WILDCARD_BINDS and not os.environ.get(ALLOWED_HOSTS_ENV):
        print(
            "Note: other devices can reach this address, but implicated only answers to this\n"
            "computer's own names. To open it from them, list the names or addresses you'll use\n"
            f"in {ALLOWED_HOSTS_ENV}, separated by commas."
        )
    if args.open:
        open_when_up(url, lambda: answers(args.host, args.port))
    print(f"implicated runs at {url} while this window is open.")
    print("The door button, at the top right of the app, stops it.", flush=True)

    if not args.reload:
        serve(args.host, args.port)
        return
    # The exit button stops this process, which then stops the app's worker.
    os.environ[SERVER_PID] = str(os.getpid())
    # uvicorn raises the Ctrl+C (or exit button) signal again once it has shut down.
    with contextlib.suppress(KeyboardInterrupt):
        uvicorn.run(
            "implicated.web:create_app",
            factory=True,
            host=args.host,
            port=args.port,
            reload=True,
        )


if __name__ == "__main__":
    main()
