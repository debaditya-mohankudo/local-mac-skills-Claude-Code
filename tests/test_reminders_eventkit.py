"""Every reminders operation goes through an EventKit child process, not AppleScript (~4s per property fetch, no recurrence)."""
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
    assert "'T'" in handler("x-apple-reminder://U")
    assert seen == {"op": op, "input": {"id": "x-apple-reminder://U"}}


def test_find_strips_prefix_and_rejects_missing_id():
    pytest.importorskip("EventKit")
    asked = []
    store = SimpleNamespace(calendarItemWithIdentifier_=lambda i: asked.append(i))
    with pytest.raises(ValueError, match="not found"):
        rem._find(store, "x-apple-reminder://U")
    assert asked == ["U"]


def _capture(monkeypatch, result):
    seen = {}

    def fake_run(cmd, input, **kw):
        seen["op"], seen["input"] = cmd[-1], json.loads(input)
        return _proc({"ok": True, "result": result})
    monkeypatch.setattr(rem.subprocess, "run", fake_run)
    return seen


def test_create_delegates_and_reports_id_and_repeat(monkeypatch):
    seen = _capture(monkeypatch, {"list": "home", "id": "x-apple-reminder://U"})
    msg = rem.handle_create("T", "home", "2027-01-01T16:30:00", "n", "weekly")
    assert msg == "Created reminder 'T' in 'home' (id x-apple-reminder://U), repeats weekly"
    assert seen == {"op": "create", "input": {
        "title": "T", "list": "home", "due_date": "2027-01-01T16:30:00", "notes": "n", "recurrence": "weekly"}}


@pytest.mark.parametrize("kw,match", [
    ({"recurrence": "hourly", "due_date": "2027-01-01"}, "Invalid recurrence"),
    ({"recurrence": "weekly"}, "needs a due_date")])
def test_create_refuses_a_recurrence_it_cannot_apply(monkeypatch, kw, match):
    monkeypatch.setattr(rem.subprocess, "run", lambda *a, **k: pytest.fail("worker started"))
    with pytest.raises(ValueError, match=match):
        rem.handle_create("T", **kw)


def test_update_delegates_and_clearing_notes_counts_as_a_change(monkeypatch):
    seen = _capture(monkeypatch, "old")
    assert rem.handle_update("U", notes="") == "Updated 'old': notes"
    assert seen == {"op": "update", "input": {"id": "U", "title": None, "due_date": None, "notes": ""}}
    with pytest.raises(ValueError, match="Nothing to update"):
        rem.handle_update("U")


def test_parse_due_keeps_wall_clock_time():
    from datetime import datetime
    assert rem._parse_due("2027-01-01T16:30:45Z") == datetime(2027, 1, 1, 16, 30)
    assert rem._parse_due("2027-01-01") == datetime(2027, 1, 1)
    with pytest.raises(ValueError, match="Invalid due_date"):
        rem._parse_due("friday")


def _reminder():
    """An unsaved EKReminder; needs the framework, not Reminders access."""
    ek = pytest.importorskip("EventKit")
    return ek, ek.EKReminder.reminderWithEventStore_(ek.EKEventStore.alloc().init())


def test_moving_the_due_date_moves_its_alarm_and_keeps_others():
    from datetime import datetime
    from Foundation import NSDate
    ek, r = _reminder()
    rem._set_due(r, "2027-01-01T16:30:00")
    other = datetime(2026, 12, 31, 9).timestamp()
    r.addAlarm_(ek.EKAlarm.alarmWithAbsoluteDate_(NSDate.dateWithTimeIntervalSince1970_(other)))
    rem._set_due(r, "2027-01-08T10:00:00")
    assert rem._due_dt(r.dueDateComponents()) == datetime(2027, 1, 8, 10)
    assert sorted(a.absoluteDate().timeIntervalSince1970() for a in r.alarms()) == [
        other, datetime(2027, 1, 8, 10).timestamp()]


def test_recurrence_order_matches_eventkit_enum():
    ek = pytest.importorskip("EventKit")
    assert [getattr(ek, f"EKRecurrenceFrequency{n.title()}") for n in rem._RECURRENCES] == [0, 1, 2, 3]
