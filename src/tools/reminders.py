"""
reminders.py
------------
MCP tool handlers for Reminders.app, ported from
local-mac-tool/Sources/LocalMacMCP/RemindersTool.swift.

Every operation goes through EventKit (PyObjC), in a short-lived child process
as calendar.py does. AppleScript is not used: Reminders.app answers each Apple
Event slowly (~4s per bulk property fetch) and its dictionary has no
recurrence rules. Reminder ids keep the AppleScript form
(`x-apple-reminder://<UUID>`), so ids stored earlier still resolve.

EventKit adds no notification for a due date, where Reminders.app does, so
create and update set an alarm at the due time themselves (_set_due).
"""
from __future__ import annotations

import json
import subprocess
import sys
import threading
import traceback
from pathlib import Path

if __name__ != "__main__":
    # Handler signatures only; the EventKit worker (this module run as __main__)
    # skips pydantic's import cost.
    from .arg_types import IsoDateTime

_REPO_ROOT = Path(__file__).resolve().parents[2]
_WORKER_TIMEOUT_S = 60
_ID_PREFIX = "x-apple-reminder://"

_RECURRENCES = ("daily", "weekly", "monthly", "yearly")


def _parse_due(due_date: str):
    """ISO-8601 -> naive local datetime. Wall-clock time is kept and any UTC
    offset dropped, as in calendar._local_dt."""
    from datetime import datetime
    try:
        dt = datetime.fromisoformat(due_date.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("Invalid due_date format. Use ISO-8601, e.g. 2026-04-11T09:00:00")
    return dt.replace(second=0, microsecond=0, tzinfo=None)


def _require_store():
    import EventKit
    if EventKit.EKEventStore.authorizationStatusForEntityType_(EventKit.EKEntityTypeReminder) != 3:
        raise RuntimeError(
            "EventKit full Reminders access not granted to the process running this server "
            "(System Settings > Privacy & Security > Reminders)")
    return EventKit.EKEventStore.alloc().init()


def _fetch(store, cals) -> list:
    """All reminders (open and completed) in `cals`. The EventKit fetch is async."""
    done = threading.Event()
    out: list = []

    def cb(rs):
        out.extend(rs or [])
        done.set()

    store.fetchRemindersMatchingPredicate_completion_(
        store.predicateForRemindersInCalendars_(cals), cb)
    if not done.wait(_WORKER_TIMEOUT_S - 5):
        raise RuntimeError("EventKit reminders fetch did not complete")
    return out


def _due_dt(comps):
    """EventKit due components -> naive local datetime, or None. A component
    EventKit leaves unset reads as a huge sentinel (NSDateComponentUndefined);
    a date-only reminder has an undefined time, taken as 00:00."""
    from datetime import datetime
    if comps is None or not 0 < comps.year() < 4000:
        return None

    def part(v):
        return v if 0 <= v < 100 else 0
    return datetime(comps.year(), comps.month(), comps.day(),
                    part(comps.hour()), part(comps.minute()), part(comps.second()))


def _due_str(comps) -> str | None:
    """Due date in the string form AppleScript's `due date as string` gave
    ("Thursday, 5 November 2026 at 18:30:00"), so callers see no change."""
    dt = _due_dt(comps)
    return f"{dt:%A}, {dt.day} {dt:%B %Y} at {dt:%H:%M:%S}" if dt else None


def _do_lists() -> dict:
    import EventKit
    store = _require_store()
    cals = list(store.calendarsForEntityType_(EventKit.EKEntityTypeReminder))
    open_by_cal: dict[str, int] = {c.calendarIdentifier(): 0 for c in cals}
    for r in _fetch(store, cals):
        if not r.isCompleted():
            open_by_cal[r.calendar().calendarIdentifier()] += 1
    return {"lists": [{"name": c.title(), "open": open_by_cal[c.calendarIdentifier()]} for c in cals]}


def _do_list(list: str = None, include_completed: bool = False) -> dict:
    import EventKit
    from datetime import datetime
    store = _require_store()
    cals = [c for c in store.calendarsForEntityType_(EventKit.EKEntityTypeReminder)
            if not list or c.title() == list]
    if list and not cals:
        raise ValueError(f"Reminder list not found: {list}")
    rows = []
    for r in _fetch(store, cals):
        done = bool(r.isCompleted())
        if done and not include_completed:
            continue
        due = r.dueDateComponents()
        rows.append(((done, r.calendar().title(), _due_dt(due) or datetime.max), {
            "id": _ID_PREFIX + r.calendarItemIdentifier(),
            "title": r.title() or "",
            "list": r.calendar().title(),
            "completed": done,
            "dueDate": _due_str(due),
            "notes": r.notes() or None,
            "priority": int(r.priority()),
        }))
    rows.sort(key=lambda row: row[0])
    return {"reminders": [entry for _, entry in rows]}


def _find(store, reminder_id: str):
    import EventKit
    item = store.calendarItemWithIdentifier_(reminder_id.removeprefix(_ID_PREFIX))
    if item is None or not item.isKindOfClass_(EventKit.EKReminder):
        raise ValueError(f"Reminder not found: {reminder_id}")
    return item


def _set_due(r, due_date: str) -> None:
    """Set the due date and an alarm at that time. An alarm at the old due time
    is replaced; alarms the user set for other times are kept."""
    import EventKit
    from Foundation import NSCalendar, NSDate, NSDateComponents, NSTimeZone
    dt = _parse_due(due_date)
    old = _due_dt(r.dueDateComponents())
    for a in r.alarms() or []:
        at = a.absoluteDate()
        if old and at is not None and abs(at.timeIntervalSince1970() - old.timestamp()) < 1:
            r.removeAlarm_(a)
    c = NSDateComponents.alloc().init()
    c.setCalendar_(NSCalendar.calendarWithIdentifier_("gregorian"))
    c.setTimeZone_(NSTimeZone.localTimeZone())
    c.setYear_(dt.year)
    c.setMonth_(dt.month)
    c.setDay_(dt.day)
    c.setHour_(dt.hour)
    c.setMinute_(dt.minute)
    c.setSecond_(0)
    r.setDueDateComponents_(c)
    r.addAlarm_(EventKit.EKAlarm.alarmWithAbsoluteDate_(
        NSDate.dateWithTimeIntervalSince1970_(dt.timestamp())))


def _do_create(title: str, list: str = None, due_date: str = None,
               notes: str = None, recurrence: str = None) -> dict:
    import EventKit
    store = _require_store()
    if list:
        cal = next((c for c in store.calendarsForEntityType_(EventKit.EKEntityTypeReminder)
                    if c.title() == list), None)
        if cal is None:
            raise ValueError(f"Reminder list not found: {list}")
    else:
        cal = store.defaultCalendarForNewReminders()
        if cal is None:
            raise ValueError("No default reminder list; pass list")
    r = EventKit.EKReminder.reminderWithEventStore_(store)
    r.setCalendar_(cal)
    r.setTitle_(title)
    if notes:
        r.setNotes_(notes)
    if due_date:
        _set_due(r, due_date)
    if recurrence:
        # EventKit's frequency enum is daily=0, weekly=1, monthly=2, yearly=3.
        r.addRecurrenceRule_(
            EventKit.EKRecurrenceRule.alloc().initRecurrenceWithFrequency_interval_end_(
                _RECURRENCES.index(recurrence), 1, None))
    ok, err = store.saveReminder_commit_error_(r, True, None)
    if not ok:
        raise RuntimeError(f"Could not create reminder: {err}")
    return {"list": cal.title(), "id": _ID_PREFIX + r.calendarItemIdentifier()}


def _do_update(id: str, title: str = None, due_date: str = None, notes: str = None) -> str:
    store = _require_store()
    r = _find(store, id)
    old_title = r.title() or ""
    if title:
        r.setTitle_(title)
    if notes is not None:
        r.setNotes_(notes)
    if due_date:
        _set_due(r, due_date)
    ok, err = store.saveReminder_commit_error_(r, True, None)
    if not ok:
        raise RuntimeError(f"Could not update reminder: {err}")
    return old_title


def _do_complete(id: str) -> str:
    store = _require_store()
    r = _find(store, id)
    title = r.title() or ""
    r.setCompleted_(True)
    ok, err = store.saveReminder_commit_error_(r, True, None)
    if not ok:
        raise RuntimeError(f"Could not complete reminder: {err}")
    return title


def _do_delete(id: str) -> str:
    store = _require_store()
    r = _find(store, id)
    title = r.title() or ""
    ok, err = store.removeReminder_commit_error_(r, True, None)
    if not ok:
        raise RuntimeError(f"Could not delete reminder: {err}")
    return title


def _run_isolated(op: str, **kwargs):
    """Run `_do_<op>` in a short-lived child (same pattern, same reason as
    calendar._run_isolated: no EventKit state survives between calls). The
    child inherits this server's TCC grant."""
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "src.tools.reminders", op],
            input=json.dumps(kwargs), capture_output=True, text=True,
            timeout=_WORKER_TIMEOUT_S, cwd=_REPO_ROOT,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"reminders {op} timed out after {_WORKER_TIMEOUT_S}s in EventKit worker")
    lines = proc.stdout.strip().splitlines()
    try:
        reply = json.loads(lines[-1])
    except (IndexError, json.JSONDecodeError):
        raise RuntimeError(
            f"reminders {op} worker produced no result (exit {proc.returncode}): "
            f"{proc.stderr.strip()[-500:] or 'no stderr'}")
    if reply["ok"] and proc.returncode == 0:
        return reply["result"]
    err_type = {"ValueError": ValueError}.get(reply["error_type"], RuntimeError)
    raise err_type(reply["error"])


def _worker_main(argv: list[str]) -> int:
    op = argv[0]
    fn = {"list": _do_list, "lists": _do_lists,
          "create": _do_create, "update": _do_update,
          "complete": _do_complete, "delete": _do_delete}.get(op)
    try:
        if fn is None:
            raise ValueError(f"Unknown reminders worker op: {op}")
        reply = {"ok": True, "result": fn(**json.loads(sys.stdin.read() or "{}"))}
    except Exception as e:  # relayed to the parent, which re-raises by type
        reply = {"ok": False, "error_type": type(e).__name__, "error": str(e)}
        traceback.print_exc()
        print(json.dumps(reply))
        return 1
    print(json.dumps(reply))
    return 0


def handle_lists() -> dict:
    """Reminder list names with open-item counts. Distinguishes an empty list
    from a missing one, which `list` (an empty list) can't."""
    return _run_isolated("lists")


def handle_list(list: str = None, include_completed: bool = False) -> dict | str:
    """List reminders. Optionally filter by list name."""
    return _run_isolated("list", list=list, include_completed=include_completed)


def handle_create(title: str, list: str = None, due_date: IsoDateTime | None = None, notes: str = None, recurrence: str = None) -> str:
    """Create a reminder. recurrence is daily, weekly, monthly or yearly, repeats from due_date and needs one."""
    if not title:
        raise ValueError("Missing required argument: title")
    if recurrence and recurrence not in _RECURRENCES:
        raise ValueError(f"Invalid recurrence: {recurrence}. Use one of {', '.join(_RECURRENCES)}")
    if recurrence and not due_date:
        raise ValueError("recurrence needs a due_date to repeat from")
    made = _run_isolated("create", title=title, list=list, due_date=due_date,
                         notes=notes, recurrence=recurrence)
    # The id lets a later update/complete/delete be joined to this create in
    # mcp_tool_calls.result_id (task:80010ea1).
    msg = f"Created reminder '{title}' in '{made['list']}' (id {made['id']})"
    return msg + (f", repeats {recurrence}" if recurrence else "")


def handle_update(id: str, title: str = None, due_date: IsoDateTime | None = None, notes: str = None) -> str:
    """Edit a reminder in place by its identifier: any of title, due_date
    (ISO-8601), notes. Fields not passed are left unchanged, a repeat rule
    included. A due date can be moved but not removed."""
    if not id:
        raise ValueError("Missing required argument: id")
    if not title and not due_date and notes is None:
        raise ValueError("Nothing to update: pass title, due_date or notes")
    old = _run_isolated("update", id=id, title=title, due_date=due_date, notes=notes)
    changed = [k for k, v in (("title", title), ("due_date", due_date),
                              ("notes", notes is not None)) if v]
    return f"Updated '{old}': {', '.join(changed)}"


def handle_complete(id: str) -> str:
    """Mark a reminder complete by its identifier."""
    if not id:
        raise ValueError("Missing required argument: id")
    title = _run_isolated("complete", id=id)
    return f"Completed: '{title}'"


def handle_delete(id: str) -> str:
    """Delete a reminder by its identifier."""
    if not id:
        raise ValueError("Missing required argument: id")
    title = _run_isolated("delete", id=id)
    return f"Deleted reminder '{title}'"


if __name__ == "__main__":
    sys.exit(_worker_main(sys.argv[1:]))
