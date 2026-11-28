"""
Single-record lookups on public_actions return None for a missing id.

They used .single(), which makes PostgREST raise when no row matches, so
GET /task/<missing id> and the admin delete of a missing id answered 500
with the database error text instead of 404 / "not found".
"""
from __future__ import annotations

from app.services.supabase_service import SupabaseService


class _Query:
    """Minimal stand-in for the supabase-py query builder."""

    def __init__(self, rows):
        self._rows = rows
        self.calls = []

    def select(self, *args):
        self.calls.append("select")
        return self

    def eq(self, column, value):
        self.calls.append(f"eq:{column}")
        self._rows = [r for r in self._rows if r.get(column) == value]
        return self

    def limit(self, n):
        self.calls.append(f"limit:{n}")
        self._rows = self._rows[:n]
        return self

    def single(self):
        raise AssertionError(".single() raises on a missing row; must not be used")

    def execute(self):
        class _Result:
            pass

        result = _Result()
        result.data = list(self._rows)
        return result


class _Client:
    def __init__(self, rows):
        self.rows = rows
        self.last_query = None

    def table(self, name):
        assert name == "public_actions"
        self.last_query = _Query(self.rows)
        return self.last_query


ROWS = [
    {"id": 1, "action": "add", "user_email": "a@example.com", "data": {}},
    {"id": 2, "action": "share", "user_email": "a@example.com", "data": {}},
]


def test_get_task_by_id_found():
    service = SupabaseService(_Client(ROWS))
    assert service.get_task_by_id(1)["id"] == 1


def test_get_task_by_id_missing_or_not_a_task_returns_none():
    service = SupabaseService(_Client(ROWS))
    assert service.get_task_by_id(999) is None
    assert service.get_task_by_id(2) is None  # a share, not a download


def test_get_action_by_id():
    service = SupabaseService(_Client(ROWS))
    assert service.get_action_by_id(2)["action"] == "share"
    assert service.get_action_by_id(999) is None
