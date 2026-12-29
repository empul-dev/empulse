"""The demo: Empulse from this checkout with invented users and titles, in a browser."""

import os
import re
import shutil
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import httpx
from playwright.sync_api import Browser, BrowserContext, sync_playwright

SCRIPT_DIR = Path(__file__).resolve().parent
ROOT = SCRIPT_DIR.parent.parent
PASSWORD = "demo"


def wait_for(server: subprocess.Popen, url: str) -> None:
    for _ in range(100):
        if server.poll() is not None:
            sys.exit(f"Server for {url} exited with status {server.returncode}, see the log")
        try:
            httpx.get(url, trust_env=False)
            return
        except httpx.TransportError:
            time.sleep(0.1)
    sys.exit(f"{url} did not start")


@contextmanager
def demo(work: Path, draw_posters: Callable[[Browser], None] | None = None) -> Iterator[tuple[Browser, str]]:
    """A browser and the address of Empulse. Everything it creates is in *work*, which is emptied first, also the log."""
    shutil.rmtree(work, ignore_errors=True)
    for folder in (work / "posters", work / "data"):
        folder.mkdir(parents=True)
    uvicorn = [sys.executable, "-m", "uvicorn", "--log-level", "warning"]
    servers = []
    with (
        socket.socket() as emby_socket, socket.socket() as empulse_socket, open(work / "log", "w") as log,
        sync_playwright() as playwright,
    ):
        for listener in (emby_socket, empulse_socket):
            listener.bind(("127.0.0.1", 0))
        emby_url = f"http://127.0.0.1:{emby_socket.getsockname()[1]}"
        base_url = f"http://127.0.0.1:{empulse_socket.getsockname()[1]}"
        environment = {
            **os.environ,
            "EMBY_URL": emby_url, "EMBY_API_KEY": "demo", "DB_PATH": str(work / "data/empulse.db"), "AUTH_PASSWORD": PASSWORD,
            "SECRET_KEY": "demo-secret-demo-secret-demo-secret", "DISABLE_UPDATE_CHECK": "true",
            "API_RATE_LIMIT_PER_MINUTE": "100000", "DEMO_POSTERS": str(work / "posters"),
            "PYTHONPATH": f"{ROOT}{os.pathsep}{SCRIPT_DIR}",
        }
        browser = playwright.chromium.launch(channel="chromium")  # unlike the headless shell, it draws WebGL on the GPU
        if draw_posters:
            draw_posters(browser)
        subprocess.run([sys.executable, SCRIPT_DIR / "seed.py"], env=environment, cwd=work, stderr=log, check=True)
        try:
            for listener, url, app in (
                (emby_socket, emby_url, ["demo_emby:app"]),
                (empulse_socket, base_url, ["--factory", "empulse.app:create_app"]),
            ):
                fd = listener.fileno()
                server = subprocess.Popen(
                    [*uvicorn, *app, "--fd", str(fd)], env=environment, cwd=work, pass_fds=(fd,), stdout=log, stderr=log
                )
                servers.append(server)
                wait_for(server, url)
            yield browser, base_url
        finally:
            for server in servers:
                if server.poll() is None:
                    server.terminate()
                server.wait()


def sign_in(context: BrowserContext, base_url: str, user: str = "") -> None:
    """As admin, or as a user of the invented Emby such as Jonas. The seasonal banner and the offer to import plays stay closed."""
    page = context.new_page()
    if user:  # an admin has to let them in first
        with page.context.browser.new_context() as admin:
            sign_in(admin, base_url)
            answer = admin.request.get(f"{base_url}/users").text()
            user_id = re.search(rf'/users/(u\d+)"[^>]*>\s*{user}\b', answer)[1]
            admin.request.put(f"{base_url}/api/users/{user_id}/enabled", data={"enabled": True}, headers={"Origin": base_url})
    page.goto(f"{base_url}/login")
    if user:
        page.fill("input[name=username]", user)
    page.fill("input[type=password]", PASSWORD)
    page.press("input[type=password]", "Enter")
    page.wait_for_url(f"{base_url}/")
    page.evaluate("""() => {
        localStorage.setItem('empulse-review-banner', new Date().getFullYear());
        localStorage.setItem('empulse-playback-import', 'closed');
    }""")
    page.close()
