"""mcp_tool_calls records which object a call acted on and which Claude session
made it, so a reminder's create can be joined to its later update/delete
(task:80010ea1)."""
from __future__ import annotations

import sqlite3

import tool_hooks

RID = "x-apple-reminder://FA0B30D5-B5A0-4D08-A4B0-D8E27594DCE0"


def _rows(db):
    with sqlite3.connect(db) as conn:
        return conn.execute(
            "SELECT domain, action, ok, result_id, session_id FROM mcp_tool_calls ORDER BY id"
        ).fetchall()


def test_create_and_delete_join_on_result_id(tool_hints_db, monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "sess-1")
    with tool_hooks.tool_called("reminders", "create", {"title": "t"}) as h:
        h["result"] = f"Created reminder 't' in 'L' (id {RID})"
    with tool_hooks.tool_called("reminders", "delete", {"id": RID}) as h:
        h["result"] = "Deleted"
    assert _rows(tool_hints_db) == [
        ("reminders", "create", 1, RID, "sess-1"),
        ("reminders", "delete", 1, RID, "sess-1"),
    ]


def test_no_session_and_no_id_are_null(tool_hints_db, monkeypatch):
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    with tool_hooks.tool_called("time", "now", {}) as h:
        h["result"] = "12:00"
    assert _rows(tool_hints_db) == [("time", "now", 1, None, None)]


def test_old_schema_gains_columns_and_keeps_rows(tmp_path, monkeypatch):
    db = tmp_path / "old.sqlite"
    with sqlite3.connect(db) as conn:
        conn.execute("""CREATE TABLE mcp_tool_calls (
            id INTEGER PRIMARY KEY AUTOINCREMENT, domain TEXT, action TEXT, args_json TEXT,
            ok INTEGER DEFAULT 1, error TEXT, blocked INTEGER DEFAULT 0, reason TEXT,
            duration_ms INTEGER, ts TIMESTAMP DEFAULT (datetime('now')))""")
        conn.execute("INSERT INTO mcp_tool_calls (domain, action) VALUES ('mail', 'read')")
    monkeypatch.setattr(tool_hooks, "_DB_PATH", str(db))
    tool_hooks.log_call("git", "commit", {"message": "m"}, ok=True, error=None, duration_ms=3)
    assert _rows(db)[0][:2] == ("mail", "read")
    assert _rows(db)[1][:3] == ("git", "commit", 1)


def test_log_call_never_raises(monkeypatch, tmp_path):
    monkeypatch.setattr(tool_hooks, "_DB_PATH", str(tmp_path / "missing-dir" / "x.sqlite"))
    tool_hooks.log_call("git", "commit", {}, ok=False, error="boom", duration_ms=0)
