"""contacts.handle_search: exact match for 1-2 char queries, shortest-first otherwise.

`whose name contains "A"` in Contacts.app times out, so short queries use an
exact `name is` lookup and longer ones are filtered in Python from one bulk
name fetch.
"""
from __future__ import annotations

import pytest

from tools import contacts

NAMES = "Amit Kumar\nAmit\nSimran\nAmitabh Bachchan\nA\nA"


@pytest.fixture
def osa(monkeypatch):
    """Fake run_osascript; records scripts. Phone lookups echo '<name> | Mobile: 1'."""
    scripts: list[str] = []

    def fake(script, timeout=30):
        scripts.append(script)
        if "name of every person" in script:
            return NAMES
        name = script.split('whose name is "')[1].split('"')[0]
        return f"{name} | Mobile: 1"

    monkeypatch.setattr(contacts, "run_osascript", fake)
    return scripts


def test_short_query_is_exact_only(osa):
    result = contacts.handle_search("A")
    assert result == "A | Mobile: 1"
    assert len(osa) == 1
    assert "name of every person" not in osa[0]
    assert "contains" not in osa[0]


def test_two_char_query_is_exact_only(osa):
    contacts.handle_search("zz")
    assert len(osa) == 1 and "contains" not in osa[0]


def test_longer_query_ranks_exact_then_shortest(osa):
    lines = contacts.handle_search("amit").splitlines()
    assert [l.split(" | ")[0] for l in lines] == ["Amit", "Amit Kumar", "Amitabh Bachchan"]


def test_limit_caps_phone_lookups(osa):
    contacts.handle_search("amit", limit=1)
    # one bulk name fetch + one phone lookup
    assert len(osa) == 2


def test_no_match_returns_empty_list(osa):
    assert contacts.handle_search("nobody") == []


def test_empty_name_raises():
    with pytest.raises(ValueError):
        contacts.handle_search("")
