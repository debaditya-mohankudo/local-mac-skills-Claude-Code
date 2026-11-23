"""
firefox_daemon.py
-----------------
A long-lived Playwright Firefox that backs the `safari` handlers (task:b72e2cc7).

Why a daemon: every `mac` call is a fresh process, and a Playwright browser
dies with the process that launched it, so tabs, cookies and "the front tab"
would vanish between calls. The daemon owns the browser; handlers talk to it
over a unix socket (JSON lines: {"op": ..., "args": {...}} -> {"ok": ...}).

Why Firefox: on 2026-11-23 a headless Chromium was dropped by NSE's Akamai
(net::ERR_HTTP2_PROTOCOL_ERROR) while a plain headed Firefox loaded the
option chain and the option-chain-v3 API. No stealth flags are used.

State: one persistent context (profile under ~/.cache/mac-browser/profile, so
cookies survive a restart), a list of pages, and one `active` page that plays
the role of Safari's front tab. `open` without new_window makes a page but
leaves `active` alone, like Safari's "open in the existing window".

Run: `python -m tools.firefox_daemon` (the client starts it on first use).
Headless is the default (passed NSE option-chain contract-info on 2026-11-23, like headed);
MAC_BROWSER_HEADLESS=0 shows the window.
"""
from __future__ import annotations

import json
import os
import socket
import sys
import time
from pathlib import Path

STATE_DIR = Path(os.environ.get("MAC_BROWSER_DIR", Path.home() / ".cache" / "mac-browser"))
SOCK = STATE_DIR / "sock"
IDLE_SECONDS = int(os.environ.get("MAC_BROWSER_IDLE", "1800"))

READ_JS = {
    "text": "document.body.innerText",
    "html": "document.documentElement.outerHTML",
    "links": "Array.from(document.querySelectorAll('a[href]')).map(a => a.href + ' | ' + a.innerText.trim()).join('\\n')",
    "title": "document.title",
    "selected": "window.getSelection().toString()",
}


class Browser:
    def __init__(self):
        from playwright.sync_api import sync_playwright
        self._pw = sync_playwright().start()
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        self.ctx = self._pw.firefox.launch_persistent_context(
            str(STATE_DIR / "profile"),
            headless=os.environ.get("MAC_BROWSER_HEADLESS", "1") != "0",
            locale="en-IN",
        )
        self.active = None

    def _live(self):
        return [p for p in self.ctx.pages if not p.is_closed()]

    def _page(self):
        if self.active is None or self.active.is_closed():
            pages = self._live()
            self.active = pages[-1] if pages else None
        if self.active is None:
            raise RuntimeError("no open tab; use open first")
        return self.active

    # -- ops ---------------------------------------------------------------
    def open(self, url, new_window=False):
        page = self.ctx.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
        if new_window or self.active is None or self.active.is_closed():
            self.active = page
            page.bring_to_front()
        return f"Opened in new window: {url}" if new_window else f"Opened: {url}"

    def navigate(self, url):
        self._page().goto(url, wait_until="domcontentloaded", timeout=45000)
        return f"Navigated: {url}"

    def current_url(self):
        return self._page().url

    def current_title(self):
        return self._page().title()

    def list_tabs(self):
        return "".join(f"Window 1 Tab {i}: {p.title()} — {p.url}\n" for i, p in enumerate(self._live(), 1))

    def close_tab(self):
        self._page().close()
        self.active = None
        return "Closed current tab."

    def close_all_tabs(self):
        for p in self._live():
            p.close()
        self.active = None
        return "Closed all tabs."

    def reload(self):
        self._page().reload(wait_until="domcontentloaded")
        return "Reloaded."

    def back(self):
        self._page().go_back(wait_until="domcontentloaded")
        return "Went back."

    def forward(self):
        self._page().go_forward(wait_until="domcontentloaded")
        return "Went forward."

    def screenshot(self, outfile=None):
        outfile = outfile or str(Path.home() / "Desktop" / "safari_screenshot.png")
        self._page().screenshot(path=outfile)
        return f"Screenshot saved: {outfile}"

    def js(self, js):
        # Indirect eval gives Safari's `do JavaScript` semantics: a script of
        # statements whose completion value is returned.
        value = self._page().evaluate("s => (0, eval)(s)", js)
        return value if isinstance(value, str) else json.dumps(value)

    def read(self, mode):
        if mode not in READ_JS:
            raise ValueError(f"Unknown mode: {mode}. Use: text|html|links|title|selected")
        return self.js(READ_JS[mode])


def serve():
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    if SOCK.exists():
        SOCK.unlink()
    # Browser first, socket second: the socket appearing means "ready". Binding
    # earlier let the client's startup pings queue behind the slow launch, time
    # out, and leave dead connections for the loop to trip over.
    browser = Browser()
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(str(SOCK))
    os.chmod(SOCK, 0o600)
    srv.listen(4)
    srv.settimeout(IDLE_SECONDS)
    try:
        while True:
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                return  # idle: let the browser close
            with conn:
                conn.settimeout(120)
                try:
                    req = json.loads(conn.makefile("r").readline())
                    if req["op"] == "ping":
                        out = {"ok": "pong"}
                    elif req["op"] == "stop":
                        conn.sendall(b'{"ok": "stopping"}\n')
                        return
                    else:
                        out = {"ok": getattr(browser, req["op"])(**req.get("args", {}))}
                except Exception as exc:  # noqa: BLE001 - reported to the caller, not fatal to the daemon
                    out = {"error": f"{type(exc).__name__}: {exc}"}
                try:
                    conn.sendall((json.dumps(out) + "\n").encode())
                except OSError:
                    pass  # the caller gave up; never let that end the daemon
    finally:
        try:
            browser.ctx.close()
            browser._pw.stop()
        finally:
            if SOCK.exists():
                SOCK.unlink()


if __name__ == "__main__":
    serve()
