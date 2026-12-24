"""Focused tests for conversational state and dialogue-management helpers.

The HTTP-level conversation flows are covered by test_routes.py. These
tests exercise state transitions directly, inside a Flask request context.
"""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import database
from app import app
from flask import session
from routes import task_routes as context
from services.task_service import add_task, complete_task, delete_task, get_task


@pytest.fixture(autouse=True)
def clock(tmp_path, monkeypatch):
    """Isolate the database, request session and conversational clock."""
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "context.db"))
    monkeypatch.setitem(app.config, "TESTING", True)
    monkeypatch.setitem(app.config, "SECRET_KEY", "context-tests-only-not-a-production-key")
    monkeypatch.setitem(app.config, "SESSION_COOKIE_SECURE", False)
    database.init_db()

    frozen = SimpleNamespace(now=1_000_000)
    # Replace only the route module's time dependency, not global time.time.
    monkeypatch.setattr(
        context, "time", SimpleNamespace(time=lambda: frozen.now)
    )

    with app.test_request_context("/api/chat", method="POST"):
        yield frozen


# ============================================================
# PENDING ACTION STATE
# ============================================================

def test_missing_pending_action_is_not_expired():
    assert context.get_pending() == (None, False)


def test_set_pending_preserves_information_and_initializes_attempts(clock):
    context.set_pending("edit_task", "task_id", title="Read CSS", due=None)

    assert session["pending"] == {
        "intent": "edit_task",
        "slot": "task_id",
        "data": {"title": "Read CSS", "due": None},
        "attempts": 0,
        "at": clock.now,
    }
    assert context.get_pending() == (session["pending"], False)


def test_new_pending_action_replaces_old_action_and_resets_attempts():
    context.set_pending("complete_task", "task_id")
    old = session["pending"]
    old["attempts"] = 1
    context.touch_pending(old)

    context.set_pending("add_task", "title", due="2026-03-03 23:59")

    assert session["pending"]["intent"] == "add_task"
    assert session["pending"]["slot"] == "title"
    assert session["pending"]["attempts"] == 0
    assert session["pending"]["data"] == {"due": "2026-03-03 23:59"}


@pytest.mark.parametrize("offset, expired", [
    (-1, False),
    (0, False),
    (1, True),
])
def test_pending_expiration_boundary(clock, offset, expired):
    context.set_pending("add_task", "title")
    clock.now += context.PENDING_TTL + offset

    pending, did_expire = context.get_pending()

    assert did_expire is expired
    if expired:
        assert pending is None
        assert "pending" not in session
        # The expiry notice is emitted only once.
        assert context.get_pending() == (None, False)
    else:
        assert pending == session["pending"]


def test_touch_pending_refreshes_age_and_preserves_attempts(clock):
    context.set_pending("delete_task", "task_id")
    clock.now += context.PENDING_TTL - 1
    pending, _ = context.get_pending()
    pending["attempts"] = 1
    pending["data"]["example"] = 2

    session.modified = False
    context.touch_pending(pending)

    assert session.modified is True
    assert session["pending"]["at"] == clock.now
    assert session["pending"]["attempts"] == 1
    assert session["pending"]["data"]["example"] == 2

    clock.now += context.PENDING_TTL - 1
    assert context.get_pending()[1] is False


def test_clear_pending_is_idempotent_and_preserves_other_state():
    task_id = add_task("Keep")
    context.remember_task(task_id, "Keep")
    original_memory = dict(session["last_task"])
    entry = {"type": "remove", "id": task_id, "label": "adding Keep"}
    context.push_undo(entry)
    context.set_pending("complete_task", "task_id")

    context.clear_pending()
    context.clear_pending()

    assert "pending" not in session
    assert session["last_task"] == original_memory
    assert session["undo_stack"] == [entry]


def test_pending_expiry_does_not_remove_other_state(clock):
    task_id = add_task("Keep")
    context.remember_task(task_id, "Keep")
    entry = {"type": "remove", "id": task_id, "label": "adding Keep"}
    context.push_undo(entry)
    context.set_pending("add_task", "title")

    clock.now += context.PENDING_TTL + 1
    assert context.get_pending() == (None, True)
    assert session["last_task"]["id"] == task_id
    assert session["undo_stack"] == [entry]


@pytest.mark.parametrize("outcome", ["invalid_input", "not_found"])
def test_failed_answers_refresh_pending_until_retry_limit(clock, outcome):
    context.set_pending("complete_task", "task_id")
    for attempt in range(1, context.MAX_ATTEMPTS + 1):
        clock.now += 1
        pending, expired = context.get_pending()
        assert expired is False

        response = context.retry_pending(pending, "Try another ID.", outcome)
        data = response.get_json()

        assert response.status_code == 200
        assert data["outcome"] == outcome
        if attempt < context.MAX_ATTEMPTS:
            assert "Try another ID." in data["response"]
            assert session["pending"]["attempts"] == attempt
            assert session["pending"]["at"] == clock.now
        else:
            assert "drop that" in data["response"]
            assert "pending" not in session


# ============================================================
# REMEMBERED TASK STATE
# ============================================================

def test_remember_task_stores_id_title_and_timestamp(clock):
    task_id = add_task("Read CSS")
    context.remember_task(task_id, "Read CSS")

    assert context.get_last_task() == {
        "id": task_id,
        "title": "Read CSS",
        "at": clock.now,
    }


def test_new_memory_replaces_previous_task(clock):
    first = add_task("First")
    second = add_task("Second")
    context.remember_task(first, "First")
    clock.now += 10

    context.remember_task(second, "Second")

    assert context.get_last_task() == {
        "id": second, "title": "Second", "at": clock.now
    }


def test_forget_task_only_removes_matching_reference():
    first = add_task("First")
    second = add_task("Second")
    context.remember_task(first, "First")

    context.forget_task(second)
    assert context.get_last_task()["id"] == first

    context.forget_task(first)
    context.forget_task(first)
    assert context.get_last_task() is None
    assert "last_task" not in session


@pytest.mark.parametrize("count", [0, 1, 2])
def test_remember_if_single_only_retains_unambiguous_result(count):
    previous = add_task("Previous")
    context.remember_task(previous, "Previous")
    results = [get_task(add_task(f"Result {i}")) for i in range(count)]

    context.remember_if_single(results)

    if count == 1:
        assert context.get_last_task()["id"] == results[0].id
        assert context.get_last_task()["title"] == results[0].title
    else:
        assert context.get_last_task() is None
        assert "last_task" not in session


@pytest.mark.parametrize("offset, expired", [
    (-1, False),
    (0, False),
    (1, True),
])
def test_last_task_expiration_boundary(clock, offset, expired):
    task_id = add_task("Keep")
    context.remember_task(task_id, "Keep")
    clock.now += context.LAST_TASK_TTL + offset

    remembered = context.get_last_task()
    if expired:
        assert remembered is None
        assert "last_task" not in session
    else:
        assert remembered["id"] == task_id


@pytest.mark.parametrize("operation", [complete_task, delete_task])
def test_memory_is_invalidated_when_task_is_no_longer_pending(operation):
    task_id = add_task("Keep")
    context.remember_task(task_id, "Keep")

    assert operation(task_id) is True
    assert context.get_last_task() is None
    assert "last_task" not in session


@pytest.mark.parametrize("task_id", [None, True, 0, -1, "1", 1.5, 2**63, 9999])
def test_invalid_or_missing_remembered_id_is_discarded(clock, task_id):
    session["last_task"] = {
        "id": task_id, "title": "Invalid or missing", "at": clock.now
    }

    assert context.get_last_task() is None
    assert "last_task" not in session


# ============================================================
# SAFE TASK-ID AND REFERENCE ANSWERS
# ============================================================

@pytest.mark.parametrize("message, expected", [
    ("2", 2),
    ("#2", 2),
    ("task 2", 2),
    ("task #2", 2),
    ("  #2.  ", 2),
    ("9223372036854775807", 2**63 - 1),
    ("0", None),
    ("-2", None),
    ("2.5", None),
    ("2,000", None),
    ("9223372036854775808", None),
    ("2 emails", None),
    ("tomorrow at 3pm", None),
    ("task 2 and task 3", None),
    ("that report", None),
    ("it", None),
])
def test_extract_pending_task_id_requires_standalone_id_or_valid_memory(
    message, expected
):
    assert context.extract_pending_task_id(message) == expected


@pytest.mark.parametrize("reference", [
    "it", "that", "this one", "the previous task", "that one"
])
def test_pending_reference_resolves_only_remembered_pending_task(reference):
    task_id = add_task("Read CSS")
    context.remember_task(task_id, "Read CSS")

    assert context.extract_pending_task_id(reference) == task_id

    complete_task(task_id)
    assert context.extract_pending_task_id(reference) is None
    assert "last_task" not in session


# ============================================================
# CLASSIFICATION OF MESSAGES WHILE WAITING
# ============================================================

@pytest.mark.parametrize(
    "slot, message, intent, title, task_id, refers_back, expected",
    [
        ("task_id", "task #2", "unknown_hint", None, None, False, "answer"),
        ("task_id", "that one", "unknown_hint", None, None, False, "answer"),
        ("task_id", "show tasks", "show_tasks", None, None, False, "side"),
        ("task_id", "find mom", "search_tasks", "mom", None, False, "side"),
        ("task_id", "find", "search_tasks", None, None, False, "command"),
        ("task_id", "delete task 2", "delete_task", None, 2, False, "command"),
        ("title", "call mom today", "unknown_hint", None, None, False, "answer"),
        ("title", "today", "tasks_today", None, None, False, "answer"),
        ("title", "show tasks", "show_tasks", None, None, False, "side"),
        ("title", "find my keys", "search_tasks", "my keys", None, False, "answer"),
        ("title", "add buy milk", "add_task", "Buy milk", None, False, "command"),
        ("title", "undo", "undo", None, None, False, "command"),
        ("title", "delete it", "delete_task", None, None, True, "command"),
        ("title", "don't delete task 2", "negated_command", None, None, False, "command"),
        ("keyword", "find dentist", "search_tasks", "dentist", None, False, "command"),
        ("keyword", "dentist", "unknown", None, None, False, "answer"),
        ("new_title", "Read CSS", "unknown_hint", None, None, False, "answer"),
        ("new_title", "rename task 2 to Buy milk", "edit_task", "Buy milk", 2, False, "command"),
        ("new_due_date", "today", "tasks_today", None, None, False, "answer"),
        ("new_due_date", "show tasks today", "tasks_today", None, None, False, "side"),
    ],
)
def test_classify_while_pending(slot, message, intent, title, task_id, refers_back, expected):
    pending = {"slot": slot}
    parsed = {
        "intent": intent,
        "task_title": title,
        "task_id": task_id,
        "due_date": None,
        "refers_back": refers_back,
        "edit_field": None,
    }

    assert context.classify_while_pending(pending, parsed, message) == expected


# ============================================================
# CONTEXTUAL REMINDERS AND UNDO STATE
# ============================================================

@pytest.mark.parametrize("intent, slot, expected", [
    ("add_task", "title", "Still waiting: what should I add?"),
    ("edit_task", "new_title", "Still waiting for the new task title."),
    ("edit_task", "new_due_date", "Still waiting for the new deadline."),
    ("search_tasks", "keyword", "Still waiting for a search keyword."),
    ("complete_task", "task_id", "Still need a task number to complete."),
    ("delete_task", "task_id", "Still need a task number to delete."),
    ("edit_task", "task_id", "Still need a task number to edit."),
])
def test_reminder_describes_missing_information(intent, slot, expected):
    reminder = context.reminder_for({"intent": intent, "slot": slot})

    assert expected in reminder
    assert "<b>cancel</b>" in reminder


def test_with_reminder_preserves_status_and_other_response_fields():
    response = context.reply(
        "not_found",
        {"response": "Original message", "tasks": []},
        status=404,
    )
    pending = {"intent": "edit_task", "slot": "new_title"}

    updated = context.with_reminder(response, pending)
    data = updated.get_json()

    assert updated.status_code == 404
    assert data["outcome"] == "not_found"
    assert data["tasks"] == []
    assert data["response"].startswith("Original message<br><br>")
    assert "Still waiting for the new task title." in data["response"]


def test_push_undo_retains_only_most_recent_entries():
    entries = [
        {"type": "remove", "id": i, "label": f"adding task {i}"}
        for i in range(1, context.MAX_UNDO + 4)
    ]
    for entry in entries:
        context.push_undo(entry)

    assert session["undo_stack"] == entries[-context.MAX_UNDO:]
    assert len(session["undo_stack"]) == context.MAX_UNDO


def test_push_undo_marks_session_modified():
    context.push_undo({"type": "remove", "id": 1, "label": "first"})
    session.modified = False

    context.push_undo({"type": "remove", "id": 2, "label": "second"})

    assert session.modified is True
    assert [entry["id"] for entry in session["undo_stack"]] == [1, 2]
