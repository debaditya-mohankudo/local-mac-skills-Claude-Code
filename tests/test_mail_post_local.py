"""Tests for mail.handle_post_local.

AppleScript is mocked: the behaviour under test is argument validation,
escaping and result handling. The Mail.app draft-then-move mechanism itself is
covered by a live check, not here.
"""
from __future__ import annotations

import pytest

import src.tools.mail as mail


def _capture(monkeypatch, output: str):
    seen = {}

    def fake(script):
        seen["script"] = script
        return output

    monkeypatch.setattr(mail, "_run_applescript", fake)
    return seen


def test_posted_reports_moved_count(monkeypatch):
    _capture(monkeypatch, "moved:1")
    r = mail.handle_post_local("claude", "[from:a] [to:b] hi", "body")
    assert r == {"status": "posted", "mailbox": "claude", "subject": "[from:a] [to:b] hi", "moved": 1}


def test_empty_subject_rejected_before_applescript(monkeypatch):
    seen = _capture(monkeypatch, "moved:1")
    with pytest.raises(ValueError, match="subject"):
        mail.handle_post_local("claude", "   ")
    assert "script" not in seen


def test_missing_mailbox_raises(monkeypatch):
    _capture(monkeypatch, "no_mailbox")
    with pytest.raises(ValueError, match="add_local_mailbox"):
        mail.handle_post_local("nope", "s")


def test_draft_never_found_is_an_error_not_success(monkeypatch):
    _capture(monkeypatch, "moved:0")
    with pytest.raises(RuntimeError, match="not found"):
        mail.handle_post_local("claude", "s")


def test_quotes_and_backslashes_are_escaped(monkeypatch):
    seen = _capture(monkeypatch, "moved:1")
    mail.handle_post_local("claude", 'say "hi"', 'a\\b "c"')
    s = seen["script"]
    assert 'subject:"say \\"hi\\""' in s
    assert 'content:"a\\\\b \\"c\\""' in s
