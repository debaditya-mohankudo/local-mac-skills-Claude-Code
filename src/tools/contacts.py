"""
contacts.py
-----------
MCP tool handler for contact search via Contacts.app (AppleScript), ported
from local-mac-tool/Sources/LocalMacMCP/ContactsTool.swift — vault-markdown
lookup dropped per user request; Contacts.app is now the sole source.
"""
from __future__ import annotations

import subprocess

from local_process import LocalProcessError, run_osascript

#: AppleScript's "Application isn't running." Raw, it says nothing about which
#: application or what to do; the caller only sees a number (task:ad9cae1c).
_APP_NOT_RUNNING = "-600"


def _launch_contacts() -> None:
    """Start Contacts.app in the background, without bringing it to the front."""
    subprocess.run(["open", "-ga", "Contacts"], capture_output=True, timeout=10, check=False)


#: Contacts returned per search. A short query ("A") matches most of the address
#: book, and walking every match's phones through Apple Events is what timed out.
DEFAULT_LIMIT = 10

#: Queries this short are matched by exact name, never as a substring.
EXACT_ONLY_MAX_LEN = 2


def _esc(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


def _run(script: str) -> str:
    """run_osascript, launching Contacts.app and retrying once on error -600."""
    try:
        return run_osascript(script)
    except LocalProcessError as exc:
        if _APP_NOT_RUNNING not in str(exc):
            raise
        # Contacts.app was closed. Launching it is the entire fix, so do it and
        # retry once rather than handing back a bare -600 the caller has to
        # decode. Only this one error is retried — anything else is a real
        # failure and must surface unchanged.
        _launch_contacts()
        try:
            return run_osascript(script)
        except LocalProcessError as retry_exc:
            raise LocalProcessError(
                "Contacts.app is not running and could not be started, so contacts "
                f"cannot be searched. Open Contacts.app and retry. ({retry_exc})"
            ) from retry_exc


def handle_search(name: str, include_email: bool = False, limit: int = DEFAULT_LIMIT):
    """Search contacts by name via Contacts.app, shortest names first.

    Queries of 1-2 characters match the exact name only.

    One bulk call fetches every name, which are filtered here; they are ranked exact match,
    then shortest name (the closest to the query), capped at ``limit``, and only
    those get their phones read. Cost is bounded by ``limit``, not by how many
    contacts the query matches.
    """
    if not name:
        raise ValueError("Missing required argument: name")

    if len(name.strip()) <= EXACT_ONLY_MAX_LEN:
        # 1-2 char queries match most of the address book as a substring; only an
        # exact name is meaningful, and `name is` is a cheap indexed lookup.
        top = [name.strip()]
    else:
        # Filter in Python: Contacts' own `whose name contains` scan times out on
        # short queries, while fetching every name in one call takes ~1.5 s.
        raw = _run(
            '''
            tell application "Contacts"
                set AppleScript's text item delimiters to linefeed
                return (name of every person) as text
            end tell
            '''
        )
        needle = name.casefold()
        seen: list[str] = []
        for n in raw.splitlines():
            if n and needle in n.casefold() and n not in seen:
                seen.append(n)
        seen.sort(key=lambda n: (n.casefold() != needle, len(n), n.casefold()))
        top = seen[: max(1, limit)]
    if not top:
        return []

    lines = []
    for n in top:
        out = _run(
            f'''
        tell application "Contacts"
            set output to ""
            repeat with p in (every person whose name is "{_esc(n)}")
                repeat with ph in phones of p
                    set output to output & "{_esc(n)}" & " | " & (label of ph) & ": " & (value of ph) & linefeed
                end repeat
            end repeat
            return output
        end tell
        '''
        )
        lines.extend(l for l in out.splitlines() if l)
    result = "\n".join(lines)
    return result if result else []
