"""list/lists/complete/delete go through an EventKit child process, not AppleScript (AppleScript cost ~4s per property fetch)."""
import json
import subprocess
from types import SimpleNamespace

import pytest

from src.tools import reminders as rem


def _proc(reply, code=0):
    return SimpleNamespace(stdout="noise\n" + json.dumps(reply), stderr="", returncode=code)


def test_list_delegates_to_worker_not_osascript(monkeypatch):
    seen = {}

    def fake_run(cmd, input, **kw):
        seen["cmd"], seen["input"] = cmd, json.loads(input)
        return _proc({"ok": True, "result": {"reminders": []}})
    monkeypatch.setattr(rem.subprocess, "run", fake_run)
    monkeypatch.setattr(rem, "run_osascript", lambda *a, **k: pytest.fail("AppleScript used"))
    assert rem.handle_list("home", True) == {"reminders": []}
    assert seen["cmd"][-2:] == ["src.tools.reminders", "list"]
    assert seen["input"] == {"list": "home", "include_completed": True}


def test_worker_value_error_is_reraised_as_value_error(monkeypatch):
    err = {"ok": False, "error_type": "ValueError", "error": "Reminder list not found: x"}
    monkeypatch.setattr(rem.subprocess, "run", lambda *a, **k: _proc(err, 1))
    with pytest.raises(ValueError, match="not found"):
        rem.handle_list("x")


def test_worker_crash_is_a_runtime_error_not_empty(monkeypatch):
    monkeypatch.setattr(rem.subprocess, "run",
                        lambda *a, **k: SimpleNamespace(stdout="", stderr="boom", returncode=1))
    with pytest.raises(RuntimeError, match="no result"):
        rem.handle_lists()


def test_timeout_is_a_runtime_error(monkeypatch):
    def boom(*a, **k):
        raise subprocess.TimeoutExpired("x", 1)
    monkeypatch.setattr(rem.subprocess, "run", boom)
    with pytest.raises(RuntimeError, match="timed out"):
        rem.handle_list()


def test_due_string_matches_applescript_form():
    c = SimpleNamespace(year=lambda: 2026, month=lambda: 11, day=lambda: 5,
                        hour=lambda: 18, minute=lambda: 30, second=lambda: 0)
    assert rem._due_str(c) == "Thursday, 5 November 2026 at 18:30:00"
    assert rem._due_str(None) is None


@pytest.mark.parametrize("handler,op", [(rem.handle_complete, "complete"), (rem.handle_delete, "delete")])
def test_complete_and_delete_delegate_to_worker(monkeypatch, handler, op):
    seen = {}

    def fake_run(cmd, input, **kw):
        seen["op"], seen["input"] = cmd[-1], json.loads(input)
        return _proc({"ok": True, "result": "T"})
    monkeypatch.setattr(rem.subprocess, "run", fake_run)
    monkeypatch.setattr(rem, "run_osascript", lambda *a, **k: pytest.fail("AppleScript used"))
    assert "'T'" in handler("x-apple-reminder://U")
    assert seen == {"op": op, "input": {"id": "x-apple-reminder://U"}}


def test_find_strips_prefix_and_rejects_missing_id():
    pytest.importorskip("EventKit")
    asked = []
    store = SimpleNamespace(calendarItemWithIdentifier_=lambda i: asked.append(i))
    with pytest.raises(ValueError, match="not found"):
        rem._find(store, "x-apple-reminder://U")
    assert asked == ["U"]
