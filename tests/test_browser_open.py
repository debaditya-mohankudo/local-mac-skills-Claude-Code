"""Tests for browser.handle_open. AppleScript is mocked; the Firefox daemon is mocked or unreachable."""
from __future__ import annotations

import src.tools.browser as browser


def _patch(monkeypatch, out=""):
    monkeypatch.setenv("MAC_BROWSER", "safari")  # these tests cover the AppleScript backend
    scripts = []

    def fake(script):
        scripts.append(script)
        return out

    monkeypatch.setattr(browser, "run_osascript", fake)
    monkeypatch.setattr(browser, "_check_allowed", lambda url: True)
    return scripts


def test_default_open_uses_open_location(monkeypatch):
    scripts = _patch(monkeypatch)
    assert browser.handle_open("https://example.com/a") == "Opened: https://example.com/a"
    assert scripts == ['tell application "Safari" to open location "https://example.com/a"']


def test_new_window_makes_a_document_and_activates(monkeypatch):
    scripts = _patch(monkeypatch)
    result = browser.handle_open("https://example.com/a", new_window=True)
    assert result == "Opened in new window: https://example.com/a"
    assert len(scripts) == 1
    assert 'make new document with properties {URL:"https://example.com/a"}' in scripts[0]
    assert "activate" in scripts[0]
    assert "open location" not in scripts[0]


def test_url_quotes_cannot_break_out_of_the_applescript_string(monkeypatch):
    scripts = _patch(monkeypatch)
    browser.handle_open('https://e.com/"&quit', new_window=True)
    browser.handle_open('https://e.com/"&quit')
    assert all('https://e.com/\\"&quit' in s for s in scripts)


def test_blocked_url_never_reaches_osascript(monkeypatch):
    scripts = _patch(monkeypatch)
    monkeypatch.setattr(browser, "_check_allowed", lambda url: False)
    try:
        browser.handle_open("https://blocked.example", new_window=True)
    except browser.LocalProcessError:
        pass
    else:
        raise AssertionError("expected LocalProcessError")
    assert scripts == []


# -- Firefox daemon routing (the default backend, task:b72e2cc7) -----------------

def _daemon(monkeypatch, reply="ok"):
    monkeypatch.delenv("MAC_BROWSER", raising=False)
    monkeypatch.setattr(browser, "_check_allowed", lambda url: True)
    monkeypatch.setattr(browser, "run_osascript", lambda s: (_ for _ in ()).throw(AssertionError("AppleScript used")))
    calls = []

    def fake(op, args):
        calls.append((op, args))
        return reply

    monkeypatch.setattr(browser, "_firefox", fake)
    return calls


def test_default_backend_routes_to_the_daemon_not_applescript(monkeypatch):
    calls = _daemon(monkeypatch)
    assert browser.handle_open("https://example.com/a", new_window=True) == "ok"
    assert calls == [("open", {"url": "https://example.com/a", "new_window": True})]


def test_daemon_args_drop_none_and_keep_defaults(monkeypatch):
    calls = _daemon(monkeypatch)
    browser.handle_screenshot()
    browser.handle_read("text")
    assert calls == [("screenshot", {}), ("read", {"mode": "text"})]


def test_blocked_url_never_reaches_the_daemon(monkeypatch):
    calls = _daemon(monkeypatch)
    monkeypatch.setattr(browser, "_check_allowed", lambda url: False)
    try:
        browser.handle_navigate("https://blocked.example")
    except browser.LocalProcessError:
        pass
    else:
        raise AssertionError("expected LocalProcessError")
    assert calls == []


def test_daemon_error_reply_becomes_local_process_error(monkeypatch):
    monkeypatch.delenv("MAC_BROWSER", raising=False)
    monkeypatch.setattr(browser, "_ensure_daemon", lambda: None)
    monkeypatch.setattr(browser, "_ask", lambda op, args, timeout=130: {"error": "RuntimeError: no open tab"})
    try:
        browser.handle_current_url()
    except browser.LocalProcessError as exc:
        assert "no open tab" in str(exc)
    else:
        raise AssertionError("expected LocalProcessError")
