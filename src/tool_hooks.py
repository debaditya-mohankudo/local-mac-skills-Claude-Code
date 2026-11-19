"""Host-agnostic pre/post hooks around every MCP tool call.

External Claude Code hooks (settings.json PreToolUse/PostToolUse) only fire
when that particular host's hook process is wired up and running. This module
is embedded directly in dispatcher.py:_wrap instead — the one choke point
every domain__action tool call already funnels through — so logging and
blocking pre-checks hold regardless of which host is driving the server.

Mirrors tool_hints.sqlite's existing bash_audit table (same DB, same shape:
ok/error/blocked/reason/ts) one level up, for MCP tool calls instead of Bash
commands.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import sqlite3
import time
from pathlib import Path
from typing import Callable

# A fixed path, not a setting, so it lives here rather than in config: config
# (pydantic-settings) costs ~110 ms to import, and `mac` imports this module to
# log every call it makes outside the dispatcher (task:80010ea1). Tests set
# _DB_PATH directly.
_DB_PATH = Path.home() / "Library/Mobile Documents/com~apple~CloudDocs/Databases/tool_hints.sqlite"


def db_path():
    return _DB_PATH

# Gate prereqs stay valid for this many seconds. Calls are persisted to
# mcp_tool_calls and queryable indefinitely, but "recently looked up" still
# means recently, not "at any point in the log" (user confirmed).
#
# Gates read the persisted table rather than process memory, so a prerequisite
# satisfied by one process (the MCP server, or one `mac` CLI invocation)
# counts for a gated call made by another — each `mac` call is its own process.
_GATE_WINDOW_S = 120.0


class Refused(PermissionError):
    """A policy refusal: a gate, or a handler refusing its own arguments (a
    vault path outside the vault). Logged as blocked. A plain PermissionError
    from the OS (e.g. a macOS privacy denial) is an ordinary error, not this."""

# Args that may carry personal data. A value longer than _TRUNCATE_LEN is
# logged as a prefix + length; a shorter one is logged as is (task:593321f0).
# Each key must be a parameter of that handler, or redaction silently never
# matches — tests/test_tool_hooks_redact.py checks this.
_TRUNCATE_KEYS: dict[tuple[str, str], list[str]] = {
    ("mail", "compose"): ["body"],
    ("imessage", "send"): ["message"],
    ("vault", "write"): ["content"],
    ("vault", "append"): ["content"],
}
_TRUNCATE_LEN = 200


def _redact(domain: str, action: str, kwargs: dict) -> dict:
    keys = _TRUNCATE_KEYS.get((domain, action))
    if not keys:
        return kwargs
    redacted = dict(kwargs)
    for key in keys:
        value = redacted.get(key)
        if isinstance(value, str) and len(value) > _TRUNCATE_LEN:
            redacted[key] = f"{value[:_TRUNCATE_LEN]}... [{len(value)} chars]"
    return redacted


# DB paths whose mcp_tool_calls schema this process has already ensured. Keyed
# by path (not a flag) because tests point _DB_PATH at a scratch file.
_SCHEMA_READY: set[str] = set()


def _connect() -> sqlite3.Connection:
    path = db_path()
    conn = sqlite3.connect(path, timeout=10)
    conn.execute("PRAGMA busy_timeout = 10000")
    if str(path) not in _SCHEMA_READY:
        _ensure_schema(conn)
        _SCHEMA_READY.add(str(path))
    return conn


def _ensure_schema(conn: sqlite3.Connection) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS mcp_tool_calls (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            domain      TEXT,
            action      TEXT,
            args_json   TEXT,
            ok          INTEGER DEFAULT 1,
            error       TEXT,
            blocked     INTEGER DEFAULT 0,
            reason      TEXT,
            duration_ms INTEGER,
            ts          TIMESTAMP DEFAULT (datetime('now')),
            found       INTEGER
        )
    """)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(mcp_tool_calls)")}
    # Added columns are nullable and add-only: the gates read this table, and
    # rows written before a column existed simply carry NULL (task:80010ea1).
    for column in ("found INTEGER", "result_id TEXT", "session_id TEXT", "contact_ids TEXT"):
        if column.split()[0] not in columns:
            conn.execute(f"ALTER TABLE mcp_tool_calls ADD COLUMN {column}")


# Ids that identify the object a call acted on, so a create can be joined to
# its later update/complete/delete. An `id` argument names the object directly
# (reminders update/complete/delete); otherwise the first id in the result
# (reminders create returns the new reminder's id in its message).
_RESULT_ID = re.compile(r"x-apple-reminder://[A-Za-z0-9-]+")


def _result_id(kwargs: dict, result: object) -> str | None:
    given = kwargs.get("id")
    if isinstance(given, str) and given:
        return given
    if isinstance(result, dict) and isinstance(result.get("id"), str):
        return result["id"]
    if isinstance(result, str):
        match = _RESULT_ID.search(result)
        if match:
            return match.group(0)
    return None


_PHONE_OR_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+|\+?\d[\d\s().-]{6,}\d")


def _normalize_address(value: str) -> str | None:
    """A comparable key for a phone number (last 10 digits) or an email (lowercased)."""
    value = value.strip()
    if "@" in value:
        return value.lower()
    digits = re.sub(r"\D", "", value)
    return digits[-10:] if len(digits) >= 7 else None


def _contact_ids(domain: str, action: str, result: object) -> str | None:
    """Space-separated normalized phones/emails in a contacts__search result, so a
    later imessage__send can check it is texting someone that search found."""
    if (domain, action) != ("contacts", "search") or not result:
        return None
    keys = {_normalize_address(m) for m in _PHONE_OR_EMAIL.findall(str(result))}
    keys.discard(None)
    return " ".join(sorted(keys)) or None


def _log_call(domain: str, action: str, kwargs: dict, *, ok: bool, error: str | None,
              duration_ms: int, blocked: bool = False, reason: str | None = None,
              found: bool | None = None, result: object = None) -> None:
    try:
        conn = _connect()
        conn.execute(
            "INSERT INTO mcp_tool_calls "
            "(domain, action, args_json, ok, error, blocked, reason, duration_ms, found,"
            " result_id, session_id, contact_ids) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (domain, action, json.dumps(_redact(domain, action, kwargs), default=str),
             int(ok), error, int(blocked), reason, duration_ms,
             None if found is None else int(found),
             _result_id(kwargs, result), os.environ.get("CLAUDE_CODE_SESSION_ID") or None,
             _contact_ids(domain, action, result) if ok else None),
        )
        conn.commit()
        conn.close()
    except Exception:
        # Logging must never break a tool call. A lost row only means a later
        # gate sees no prerequisite and refuses — the safe direction.
        pass


def _contacts_search_found(kwargs: dict, result: object) -> bool:
    """False when contacts__search found nobody (handle_search returns [])."""
    return bool(result)


# Per-(domain, action) result-quality checks. A call with no entry here has no
# such notion — its `found` is recorded as None and gates that don't care
# about it (e.g. mail__read for the mail__delete gate) are unaffected.
_FOUND_CHECKS: dict[tuple[str, str], Callable[[dict, object], bool]] = {
    ("contacts", "search"): _contacts_search_found,
}


def _found(domain: str, action: str, kwargs: dict, result: object) -> bool | None:
    check = _FOUND_CHECKS.get((domain, action))
    if check is None:
        return None
    try:
        return bool(check(kwargs, result))
    except Exception:
        return None


def _recent_call(call_name: str, window_s: float = _GATE_WINDOW_S) -> tuple[bool, bool | None]:
    """(happened, found) for the most recent successful `call_name` within the
    window, read from mcp_tool_calls. A read failure counts as "not happened",
    so a gate fails closed."""
    domain, _, action = call_name.partition("__")
    try:
        with contextlib.closing(_connect()) as conn:
            row = conn.execute(
                "SELECT found FROM mcp_tool_calls "
                "WHERE domain = ? AND action = ? AND ok = 1 AND blocked = 0 "
                "AND ts >= datetime('now', ?) ORDER BY id DESC LIMIT 1",
                (domain, action, f"-{int(window_s)} seconds"),
            ).fetchone()
    except Exception:
        return False, None
    if row is None:
        return False, None
    return True, None if row[0] is None else bool(row[0])


def _called_recently(call_name: str, window_s: float = _GATE_WINDOW_S) -> bool:
    return _recent_call(call_name, window_s)[0]


def _last_found(call_name: str, window_s: float = _GATE_WINDOW_S) -> bool | None:
    """`found` of the most recent matching call within the window, or None if
    no such call happened (caller should treat that as "not satisfied")."""
    happened, found = _recent_call(call_name, window_s)
    return found if happened else None


def _previous_call_found_recipient(recipient: object) -> bool:
    """True when the immediately preceding logged call (any domain) was a successful
    contacts__search that found this recipient's phone or email. No time window:
    nothing ran in between, so a scheduled send that sleeps after its search
    still passes. Fails closed on any read problem."""
    key = _normalize_address(recipient) if isinstance(recipient, str) else None
    if not key:
        return False
    try:
        with contextlib.closing(_connect()) as conn:
            row = conn.execute(
                "SELECT domain, action, ok, blocked, found, contact_ids "
                "FROM mcp_tool_calls ORDER BY id DESC LIMIT 1"
            ).fetchone()
    except Exception:
        return False
    if row is None:
        return False
    domain, action, ok, blocked, found, contact_ids = row
    return (domain, action) == ("contacts", "search") and bool(ok) and not blocked \
        and bool(found) and key in (contact_ids or "").split()


def _imessage_guard(domain: str, action: str, kwargs: dict) -> None:
    if domain != "imessage" or action != "send":
        return
    if _previous_call_found_recipient(kwargs.get("recipient")):
        return
    found = _last_found("contacts__search")
    if found is None:
        raise Refused(
            f"Refused: imessage__send requires contacts__search within the last "
            f"{int(_GATE_WINDOW_S)}s. Call contacts__search first, then retry."
        )
    if found is False:
        raise Refused(
            "Refused: imessage__send — the most recent contacts__search within "
            f"the last {int(_GATE_WINDOW_S)}s found no matching contact. "
            "Confirm the recipient before sending, or search again with the right name."
        )


def _mail_guard(domain: str, action: str, kwargs: dict) -> None:
    if domain == "mail" and action == "delete" and not _called_recently("mail__read"):
        raise Refused(
            f"Refused: mail__delete requires mail__read within the last "
            f"{int(_GATE_WINDOW_S)}s. Call mail__read first, then retry."
        )


_PRECHECKS = (_imessage_guard, _mail_guard)


@contextlib.contextmanager
def tool_called(domain: str, action: str, kwargs: dict):
    """Wrap one dispatcher call: pre-check gates, then log on exit.

    Raises Refused (and logs blocked=1) if a pre-check refuses the
    call. Otherwise yields a single-key holder dict the caller must set
    holder["result"] on after calling the handler — that's how a later gate
    (e.g. imessage__send needing contacts__search to have found someone) gets
    to see the handler's return value, not just that it was called. Logs the
    outcome, with its `found` quality flag on success; that row is what later
    gates read.
    """
    for check in _PRECHECKS:
        try:
            check(domain, action, kwargs)
        except Refused as exc:
            _log_call(domain, action, kwargs, ok=False, error=str(exc),
                       duration_ms=0, blocked=True, reason=str(exc))
            raise

    start = time.monotonic()
    error: str | None = None
    # A handler refusing its own arguments (e.g. a vault path that resolves
    # outside the vault, checked in tools.vault._vault_path) is a block too.
    blocked = False
    holder: dict = {}
    try:
        yield holder
    except Exception as exc:
        error = str(exc)
        blocked = isinstance(exc, Refused)
        raise
    finally:
        duration_ms = int((time.monotonic() - start) * 1000)
        found = _found(domain, action, kwargs, holder.get("result")) if error is None else None
        _log_call(domain, action, kwargs, ok=error is None, error=error, duration_ms=duration_ms,
                  blocked=blocked, reason=error if blocked else None, found=found,
                  result=holder.get("result"))


def log_call(domain: str, action: str, kwargs: dict, *, ok: bool, error: str | None,
             duration_ms: int, result: object = None) -> None:
    """Log a call that did not go through tool_called -- a `mac` verb cli-graph
    implements itself (task:80010ea1). No gates run; never raises."""
    _log_call(domain, action, kwargs, ok=ok, error=error, duration_ms=duration_ms, result=result)
