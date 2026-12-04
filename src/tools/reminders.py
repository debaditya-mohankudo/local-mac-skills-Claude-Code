"""
reminders.py
------------
MCP tool handlers for Reminders.app via AppleScript, ported from
local-mac-tool/Sources/LocalMacMCP/RemindersTool.swift (which used native
EventKit — AppleScript's `tell application "Reminders"` covers the same
ground for list/create/update/complete/delete (plus `lists`), referencing reminders by their
AppleScript `id` property, which is stable like EventKit's
calendarItemIdentifier).

`list`, `lists`, `complete` and `delete` go through
EventKit (PyObjC), in a short-lived child process as calendar.py does: the
AppleScript versions cost ~4s per bulk
property fetch (~23s for `list`, ~7.5s for `lists`) because Reminders.app
answers each Apple Event slowly; EventKit does the same read in ~1s. Reminder
ids are emitted in the AppleScript form (`x-apple-reminder://<UUID>`), so
update, which still looks reminders up through AppleScript, accepts them
unchanged. create and update stay on AppleScript.

Performance note (AppleScript paths): naive per-item AppleScript property access (`id of r`,
`due date of r`, ... inside a `repeat with r in reminders of lst`) is
pathologically slow — one Apple Event round-trip per property per item,
measured at ~24s for 14 items with just id+name. Fetching whole properties
in bulk (`id of every reminder of lst`) does the same work in one round-trip
per property per list — measured at ~9s for 45 items with all 6 fields.
Every script below uses the bulk form.

Record/field separators use ASCII control characters (unit/record
separator), not "|||"/"\\n" — reminder bodies can contain literal newlines,
which would corrupt naive newline-based record splitting.

Known gap vs. the Swift tool: recurrence (daily/weekly/monthly/yearly) is
NOT supported here — Reminders.app's AppleScript dictionary doesn't expose
recurrence-rule creation. A recurrence argument is accepted but ignored with
a note in the return value, rather than silently dropped without saying so.
"""
from __future__ import annotations

import json
import subprocess
import sys
import threading
import traceback
from pathlib import Path

from local_process import run_osascript

if __name__ != "__main__":
    # Handler signatures only; the EventKit worker (this module run as __main__)
    # skips pydantic's import cost.
    from .arg_types import IsoDateTime

_REPO_ROOT = Path(__file__).resolve().parents[2]
_WORKER_TIMEOUT_S = 60
_ID_PREFIX = "x-apple-reminder://"

_FIELD_SEP = "ASCII character 31"  # unit separator
_REC_SEP = "ASCII character 30"    # record separator


def _escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')


def _missing(s: str) -> str | None:
    return None if s in ("", "missing value") else s


def _due_date_script(due_date: str, var: str) -> str:
    """AppleScript setting `var`'s due date. Built via `current date` plus
    explicit component assignment rather than an ISO string literal
    (locale-fragile); day is reset to 1 first so e.g. a 31st `current date`
    can't overflow when the month is set."""
    from datetime import datetime
    try:
        dt = datetime.fromisoformat(due_date.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("Invalid due_date format. Use ISO-8601, e.g. 2026-04-11T09:00:00")
    return f'''
            set dueD to current date
            set day of dueD to 1
            set year of dueD to {dt.year}
            set month of dueD to {dt.month}
            set day of dueD to {dt.day}
            set hours of dueD to {dt.hour}
            set minutes of dueD to {dt.minute}
            set seconds of dueD to 0
            set due date of {var} to dueD
        '''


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
    """Create a reminder. recurrence is NOT supported (AppleScript limitation) — accepted but ignored."""
    if not title:
        raise ValueError("Missing required argument: title")

    list_clause = f'list "{_escape(list)}"' if list else "default list"
    props = [f'name:"{_escape(title)}"']
    if notes:
        props.append(f'body:"{_escape(notes)}"')

    due_set = _due_date_script(due_date, "newReminder") if due_date else ""

    script = f'''
        tell application "Reminders"
            set targetList to {list_clause}
            set newReminder to make new reminder at end of targetList with properties {{{", ".join(props)}}}
            {due_set}
            return (name of targetList) & "|||" & (id of newReminder)
        end tell
        '''
    result = run_osascript(script)
    list_name, _, reminder_id = result.partition("|||")
    # The id lets a later update/complete/delete be joined to this create in
    # mcp_tool_calls.result_id (task:80010ea1).
    msg = f"Created reminder '{title}' in '{list_name}' (id {reminder_id.strip()})"
    if recurrence:
        msg += f" (recurrence '{recurrence}' NOT applied — unsupported via AppleScript)"
    return msg


def _act_on_reminder_script(reminder_id: str, action: str) -> str:
    """Bulk-fetch ids per list to find the matching index, then act on it by
    index (`reminder N of lst`) — avoids the slow per-item property scan."""
    escaped = _escape(reminder_id)
    return f'''
        tell application "Reminders"
            repeat with lst in lists
                set idList to id of every reminder of lst
                repeat with i from 1 to count of idList
                    if (item i of idList) is "{escaped}" then
                        set r to reminder i of lst
                        set rName to name of r
                        {action}
                        return rName
                    end if
                end repeat
            end repeat
            error "Reminder not found: {escaped}"
        end tell
        '''


def handle_update(id: str, title: str = None, due_date: IsoDateTime | None = None, notes: str = None) -> str:
    """Edit a reminder in place by its identifier: any of title, due_date
    (ISO-8601), notes. Fields not passed are left unchanged. A due date can
    be moved but not removed -- Reminders' AppleScript rejects both
    `set due date to missing value` and `delete due date`."""
    if not id:
        raise ValueError("Missing required argument: id")
    actions = []
    if title:
        actions.append(f'set name of r to "{_escape(title)}"')
    if notes is not None:
        actions.append(f'set body of r to "{_escape(notes)}"')
    if due_date:
        actions.append(_due_date_script(due_date, "r"))
    if not actions:
        raise ValueError("Nothing to update: pass title, due_date or notes")
    old = run_osascript(_act_on_reminder_script(id, "\n".join(actions)))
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
