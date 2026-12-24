"""API and conversational-state integration tests for the Flask application.

Keep context tests in this file: they exercise actual HTTP request/response
handling through Flask's test client and signed sessions.
"""

import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import database
from app import app
from chatbot import chatbot_engine
from routes import task_routes
from routes.task_routes import LAST_TASK_TTL, PENDING_TTL, MAX_UNDO
from services.task_service import add_task, complete_task, get_task, get_tasks


@pytest.fixture
def client(tmp_path, monkeypatch):
    """Use a fresh database and client; restore app config after each test."""
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "test.db"))
    monkeypatch.setitem(app.config, "TESTING", True)
    monkeypatch.setitem(app.config, "SECRET_KEY", "route-tests-only-not-a-production-key")
    monkeypatch.setitem(app.config, "SESSION_COOKIE_SECURE", False)
    database.init_db()
    return app.test_client()


@pytest.fixture(autouse=True)
def freeze_clock(monkeypatch):
    """Keep NLP dates and route deadline comparisons on the same clock."""
    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 3, 2, 10, 30, tzinfo=tz)

    monkeypatch.setattr(chatbot_engine, "datetime", FixedDateTime)
    monkeypatch.setattr(task_routes, "datetime", FixedDateTime)


def turn(client, message, *, source=None, outcome=None, status=200):
    payload = {"message": message}
    if source is not None:
        payload["source"] = source

    response = client.post("/api/chat", json=payload)
    assert response.status_code == status, response.get_data(as_text=True)
    assert response.is_json
    data = response.get_json()
    assert isinstance(data["response"], str)
    assert isinstance(data["outcome"], str)
    if outcome is not None:
        assert data["outcome"] == outcome, data
    return data


def say(client, message):
    return turn(client, message)["response"]


def last_task(client):
    with client.session_transaction() as state:
        return state.get("last_task")


def pending_action(client):
    with client.session_transaction() as state:
        return state.get("pending")


def interaction_logs():
    with database.get_connection() as conn:
        rows = conn.execute("""
            SELECT user_input, detected_intent, input_method, outcome
            FROM logs ORDER BY id
        """).fetchall()
    return [tuple(row) for row in rows]


# ============================================================
# BASIC CHAT BEHAVIOUR
# ============================================================

def test_empty_message(client):
    response = client.post("/api/chat", json={"message": ""})
    assert response.status_code == 400
    assert response.get_json()["outcome"] == "invalid_input"
    assert "Please type something" in response.get_json()["response"]
    assert get_tasks() == []
    assert interaction_logs() == []


def test_add_and_show(client):
    assert "I added 'Buy milk'" in say(client, "add buy milk")
    assert "Buy milk" in say(client, "show tasks")


def test_add_with_date_shows_due(client):
    assert "Due:" in say(client, "add dentist appointment tomorrow")
    assert get_tasks()[0].due_date == "2026-03-03 23:59"


def test_count_tasks(client):
    say(client, "add buy milk")
    say(client, "add call mom")
    assert "<b>2</b>" in say(client, "how many tasks do I have")


def test_unknown_hint_response(client):
    assert "Did you want to add something" in say(client, "get milk")


def test_logging_records_intent(client):
    turn(client, "show tasks", outcome="success")
    assert interaction_logs() == [
        ("show tasks", "show_tasks", "chat", "success")
    ]


# ============================================================
# TASK LISTINGS AND DEADLINES
# ============================================================

def test_tasks_endpoint_flags_overdue(client):
    add_task("Old", "2020-01-01 10:00")
    add_task("Future", "2999-01-01 10:00")
    data = client.get("/api/tasks").get_json()
    by_title = {t["title"]: t for t in data}
    assert by_title["Old"]["overdue"] is True
    assert by_title["Future"]["overdue"] is False


def test_show_overdue_lists_old_tasks(client):
    add_task("Old", "2020-01-01 10:00")
    assert "Overdue tasks" in say(client, "show overdue tasks")


def test_show_overdue_empty(client):
    assert "Nothing is overdue" in say(client, "show overdue tasks")


# ============================================================
# SLOT-FILLING AND CANCELLATION
# ============================================================

def test_complete_asks_then_fills_id(client):
    say(client, "add buy milk")
    assert "Which task ID" in say(client, "complete task")
    assert "completed" in say(client, "1")
    assert get_tasks() == []


def test_delete_asks_then_fills_id(client):
    say(client, "add buy milk")
    assert "Which task ID" in say(client, "delete task")
    assert "deleted" in say(client, "1")
    assert get_tasks() == []


def test_cancel_clears_pending(client):
    say(client, "add buy milk")
    say(client, "complete task")
    say(client, "cancel")
    assert "completed" not in say(client, "1")
    assert len(get_tasks()) == 1


def test_cancel_without_pending_reports_no_change(client):
    data = turn(client, "cancel")
    assert data["outcome"] == "no_change"
    assert "no unfinished operation" in data["response"]
    assert pending_action(client) is None


def test_new_command_interrupts_pending(client):
    say(client, "add buy milk")
    say(client, "add call mom")
    say(client, "complete task")
    say(client, "delete task 2")   
    say(client, "1")               
    assert [t.title for t in get_tasks()] == ["Buy milk"]


def test_gives_up_after_two_bad_answers(client):
    say(client, "add buy milk")
    say(client, "complete task")
    say(client, "banana")
    assert "drop that" in say(client, "pear")
    say(client, "1")
    assert len(get_tasks()) == 1


def test_add_keeps_date_when_title_missing(client):
    assert "What should I add" in say(client, "remind me tomorrow")
    say(client, "call mom")
    task = get_tasks()[0]
    assert task.title == "Call mom"
    assert task.due_date == "2026-03-03 23:59"


def test_search_asks_for_keyword(client):
    say(client, "add book dentist")
    assert "search for" in say(client, "find")
    assert "dentist" in say(client, "dentist").lower()


def test_search_no_results(client):
    say(client, "add buy milk")
    assert "No pending tasks match" in say(client, "find zebra")


# ============================================================
# NOT-FOUND AND EDIT OPERATIONS
# ============================================================

def test_complete_nonexistent_task(client):
    data = turn(client, "complete task 99", outcome="not_found")
    assert "couldn't find" in data["response"]
    assert pending_action(client) is None


def test_edit_nonexistent_task(client):
    data = turn(client, "rename task 99 to something", outcome="not_found")
    assert "couldn't find" in data["response"]
    assert pending_action(client) is None


def test_edit_without_new_value_prompts(client):
    say(client, "add buy milk")
    data = turn(client, "rename task 1")
    assert data["outcome"] == "slot_prompt"
    assert "new title" in data["response"]
    assert pending_action(client)["slot"] == "new_title"


def test_edit_changes_title(client):
    say(client, "add buy milk")
    assert "updated" in say(client, "rename task 1 to buy vegetables")
    assert get_tasks()[0].title == "Buy vegetables"


# ============================================================
# UNDO HISTORY
# ============================================================

def test_undo_with_empty_history(client):
    assert "nothing to undo" in say(client, "undo")


def test_undo_add_removes_task(client):
    say(client, "add buy milk")
    assert "Undid adding" in say(client, "undo")
    assert get_tasks() == []


def test_undo_delete_restores_task_with_same_id(client):
    say(client, "add buy milk")
    say(client, "delete task 1")
    assert get_tasks() == []
    assert "Undid deleting" in say(client, "undo")
    restored = get_tasks()[0]
    assert restored.id == 1
    assert restored.title == "Buy milk"


def test_undo_complete_restores_task(client):
    say(client, "add buy milk")
    say(client, "complete task 1")
    assert get_tasks() == []
    say(client, "undo")
    assert get_tasks()[0].title == "Buy milk"


def test_undo_edit_restores_old_title(client):
    say(client, "add buy milk")
    say(client, "rename task 1 to buy vegetables")
    say(client, "undo")
    assert get_tasks()[0].title == "Buy milk"


def test_undo_goes_back_step_by_step(client):
    say(client, "add buy milk")
    say(client, "add call mom")
    say(client, "undo")
    assert [t.title for t in get_tasks()] == ["Buy milk"]
    say(client, "undo")
    assert get_tasks() == []
    assert "nothing to undo" in say(client, "undo")


def test_undo_history_is_capped(client):
    for _ in range(MAX_UNDO + 2):
        turn(client, "add buy milk", outcome="success")
    with client.session_transaction() as state:
        assert len(state["undo_stack"]) == MAX_UNDO

    for _ in range(MAX_UNDO):
        turn(client, "undo", outcome="success")

    turn(client, "undo", outcome="no_change")
    assert len(get_tasks()) == 2


# ============================================================
# CONTEXTUAL REFERENCES AND MEMORY
# ============================================================

def test_add_remembers_task(client):
    say(client, "add buy milk")
    assert last_task(client)["id"] == 1
    assert last_task(client)["title"] == "Buy milk"


def test_slot_fill_add_remembers_task(client):
    say(client, "add")
    say(client, "call mom")
    assert last_task(client)["title"] == "Call mom"


def test_complete_forgets_task(client):
    say(client, "add buy milk")
    say(client, "complete task 1")
    assert last_task(client) is None


def test_delete_forgets_task(client):
    say(client, "add buy milk")
    say(client, "delete task 1")
    assert last_task(client) is None


def test_completing_other_task_keeps_memory(client):
    say(client, "add buy milk")
    say(client, "add call mom")
    say(client, "complete task 1")
    assert last_task(client)["title"] == "Call mom"


def test_edit_updates_remembered_title(client):
    say(client, "add buy milk")
    say(client, "rename task 1 to buy vegetables")
    assert last_task(client)["title"] == "Buy vegetables"


def test_search_single_result_remembers(client):
    say(client, "add book dentist")
    say(client, "add buy milk")
    say(client, "find dentist")
    assert last_task(client)["title"] == "Book dentist"


def test_search_multiple_results_forgets_memory(client):
    say(client, "add buy milk")
    say(client, "add buy bread")
    say(client, "add call mom")
    say(client, "find buy")
    assert last_task(client) is None


def test_show_single_task_remembers(client):
    say(client, "add buy milk")
    say(client, "show tasks")
    assert last_task(client)["title"] == "Buy milk"


def test_undo_delete_remembers_restored_task(client):
    say(client, "add buy milk")
    say(client, "delete task 1")
    say(client, "undo")
    assert last_task(client)["title"] == "Buy milk"


def test_undo_add_forgets_task(client):
    say(client, "add buy milk")
    say(client, "undo")
    assert last_task(client) is None

def test_complete_it_targets_last_added(client):
    say(client, "add buy milk")
    say(client, "add call mom")
    assert "Call mom" in say(client, "complete it")
    assert [t.title for t in get_tasks()] == ["Buy milk"]


def test_delete_that_after_single_search(client):
    say(client, "add book dentist")
    say(client, "add buy milk")
    say(client, "find dentist")
    say(client, "delete that")
    assert [t.title for t in get_tasks()] == ["Buy milk"]


def test_rename_it(client):
    say(client, "add buy milk")
    say(client, "rename it to buy vegetables")
    assert get_tasks()[0].title == "Buy vegetables"


def test_reschedule_it_with_time(client):
    say(client, "add buy milk")
    say(client, "reschedule it to tomorrow at 3pm")
    assert get_tasks()[0].due_date == "2026-03-03 15:00"


def test_reference_without_context(client):
    assert "not sure which task" in turn(
        client, "complete it", outcome="invalid_input"
    )["response"]


def test_reference_after_list_is_ambiguous(client):
    say(client, "add buy milk")
    say(client, "add call mom")
    say(client, "show tasks")
    assert "not sure which task" in say(client, "delete it")
    assert len(get_tasks()) == 2


def test_reference_after_complete_is_forgotten(client):
    say(client, "add buy milk")
    say(client, "complete task 1")
    assert "not sure which task" in say(client, "delete it")


def test_slot_answer_can_be_a_reference(client):
    say(client, "add buy milk")
    say(client, "add call mom")
    say(client, "complete task")
    assert "completed" in say(client, "that one")
    assert [t.title for t in get_tasks()] == ["Buy milk"]


def test_cancel_that_clears_pending(client):
    say(client, "add buy milk")
    say(client, "complete task")
    assert "cancelled" in say(client, "cancel that")
    say(client, "1")
    assert len(get_tasks()) == 1


def test_it_works_after_undo(client):
    say(client, "add buy milk")
    say(client, "add call mom")
    say(client, "delete task 2")
    say(client, "undo")
    assert "Call mom" in say(client, "complete it")


# ============================================================
# SIDE QUESTIONS DURING PENDING ACTIONS
# ============================================================

def test_side_question_keeps_pending_id(client):
    say(client, "add buy milk")
    say(client, "add call mom")
    say(client, "complete task")
    reply = say(client, "show tasks")
    assert "Here are your tasks" in reply
    assert "Still need a task number" in reply
    assert "completed" in say(client, "2")
    assert [t.title for t in get_tasks()] == ["Buy milk"]


def test_search_during_pending_id_then_answer_with_reference(client):
    say(client, "add buy milk")
    say(client, "add call mom")
    say(client, "complete task")
    reply = say(client, "find mom")
    assert "Call mom" in reply and "Still need a task number" in reply
    assert "completed" in say(client, "that one")
    assert [t.title for t in get_tasks()] == ["Buy milk"]


def test_side_question_during_add_keeps_pending(client):
    say(client, "add buy milk")
    say(client, "add")
    reply = say(client, "how many tasks do I have")
    assert "<b>1</b>" in reply and "Still waiting" in reply
    say(client, "call mom")
    assert "Call mom" in [t.title for t in get_tasks()]


def test_side_question_does_not_count_as_failed_answer(client):
    say(client, "add buy milk")
    say(client, "complete task")
    say(client, "show tasks")
    say(client, "show tasks")
    say(client, "banana")           
    assert "completed" in say(client, "1")


def test_title_containing_command_word_is_a_title(client):
    say(client, "add")
    assert "I added 'Find my keys'" in say(client, "find my keys")


def test_follow_up_title_extracts_deadline(client):
    turn(client, "add", outcome="slot_prompt")
    turn(client, "call mom today", outcome="success")
    task = get_tasks()[0]
    assert task.title == "Call mom"
    assert task.due_date == "2026-03-02 23:59"
    assert pending_action(client) is None


def test_add_replaces_pending_add(client):
    say(client, "add")
    say(client, "add buy milk")
    assert [t.title for t in get_tasks()] == ["Buy milk"]
    assert "Still waiting" not in say(client, "show tasks")


def test_undo_interrupts_pending_add(client):
    say(client, "add buy milk")
    say(client, "add")
    assert "Undid adding" in say(client, "undo")
    assert get_tasks() == []


def test_new_search_replaces_pending_keyword(client):
    say(client, "add book dentist")
    say(client, "find")
    assert "Book dentist" in say(client, "find dentist")
    assert "Still waiting" not in say(client, "show tasks")


def test_side_question_is_logged(client):
    say(client, "add buy milk")
    say(client, "complete task")
    say(client, "show tasks")
    with database.get_connection() as conn:
        intents = [r["detected_intent"] for r in conn.execute("SELECT detected_intent FROM logs")]
    assert "show_tasks_side_question" in intents


# ============================================================
# CONTEXT EXPIRATION AND RESET
# ============================================================

def age(client, key, seconds):
    """Make a stored context look `seconds` older."""
    with client.session_transaction() as s:
        s[key] = {**s[key], "at": s[key]["at"] - seconds}  


def test_last_task_expires(client):
    say(client, "add buy milk")
    age(client, "last_task", LAST_TASK_TTL + 1)
    assert "not sure which task" in turn(
        client, "complete it", outcome="invalid_input"
    )["response"]
    assert len(get_tasks()) == 1
    assert last_task(client) is None


def test_fresh_last_task_still_works(client):
    say(client, "add buy milk")
    age(client, "last_task", LAST_TASK_TTL - 60)
    assert "completed" in say(client, "complete it")


def test_pending_expires(client):
    say(client, "add buy milk")
    say(client, "complete task")
    age(client, "pending", PENDING_TTL + 1)
    data = turn(client, "1", outcome="expired")
    assert data["pending_expired"] is True
    assert "timed out" in data["response"]
    assert pending_action(client) is None
    assert len(get_tasks()) == 1


def test_fresh_pending_still_works(client):
    say(client, "add buy milk")
    say(client, "complete task")
    age(client, "pending", PENDING_TTL - 60)
    assert "completed" in say(client, "1")


def test_side_question_restarts_pending_clock(client):
    say(client, "add buy milk")
    say(client, "complete task")
    age(client, "pending", PENDING_TTL - 30)
    say(client, "show tasks")                  
    age(client, "pending", PENDING_TTL - 30)   
    assert "completed" in say(client, "1")


def test_cancel_after_expiry_reports_timeout(client):
    say(client, "add buy milk")
    say(client, "complete task")
    age(client, "pending", PENDING_TTL + 1)
    data = turn(client, "cancel", outcome="expired")
    assert "timed out" in data["response"]
    assert data["pending_expired"] is True
    assert pending_action(client) is None


def test_reset_clears_context_but_keeps_undo(client):
    say(client, "add buy milk")
    say(client, "complete task")               
    assert client.post("/api/reset").get_json() == {"ok": True}

    with client.session_transaction() as s:
        assert "pending" not in s
    assert last_task(client) is None

    say(client, "1")                           
    assert len(get_tasks()) == 1
    assert "Undid adding" in say(client, "undo")


# ============================================================
# HTTP CONTRACT AND REQUEST VALIDATION
# ============================================================

def test_home_renders_interface(client):
    response = client.get("/")

    assert response.status_code == 200
    assert response.mimetype == "text/html"
    assert b'id="chatbox"' in response.data
    assert b'id="task-list"' in response.data


@pytest.mark.parametrize("payload", [
    {},
    {"message": None},
    {"message": 123},
    {"message": []},
    {"message": "   "},
    [],
    None,
])
def test_invalid_chat_payload_returns_400_without_mutation(client, payload):
    response = client.post(
        "/api/chat", data=json.dumps(payload), content_type="application/json"
    )

    assert response.status_code == 400
    assert response.get_json()["outcome"] == "invalid_input"
    assert get_tasks() == []
    assert interaction_logs() == []
    assert pending_action(client) is None


@pytest.mark.parametrize("body, content_type", [
    ("{", "application/json"),
    ("add buy milk", "text/plain"),
])
def test_invalid_json_or_content_type(client, body, content_type):
    response = client.post("/api/chat", data=body, content_type=content_type)

    assert response.status_code == 400
    assert response.get_json()["outcome"] == "invalid_input"
    assert get_tasks() == []
    assert interaction_logs() == []


def test_oversized_chat_request_returns_413(client):
    limit = app.config["MAX_CONTENT_LENGTH"]
    response = client.post("/api/chat", json={"message": "x" * (limit + 1)})

    assert response.status_code == 413
    assert get_tasks() == []
    assert interaction_logs() == []


def test_tasks_endpoint_exact_contract_and_order(client):
    old = add_task("Old", "2026-03-02 09:00")
    future = add_task("Future", "2026-03-03 15:00")
    no_date = add_task("No deadline")
    finished = add_task("Finished", "2026-03-02 08:00")
    complete_task(finished)

    response = client.get("/api/tasks")
    assert response.status_code == 200
    assert response.is_json
    assert response.get_json() == [
        {"id": no_date, "title": "No deadline", "due_date": None,
         "status": "pending", "overdue": False},
        {"id": future, "title": "Future", "due_date": "2026-03-03 15:00",
         "status": "pending", "overdue": False},
        {"id": old, "title": "Old", "due_date": "2026-03-02 09:00",
         "status": "pending", "overdue": True},
    ]
    assert interaction_logs() == []


def test_empty_tasks_endpoint_returns_array(client):
    response = client.get("/api/tasks")
    assert response.status_code == 200
    assert response.get_json() == []


def test_show_today_only_lists_pending_tasks_due_today(client):
    today = add_task("Today's appointment", "2026-03-02 17:00")
    add_task("Tomorrow's appointment", "2026-03-03 17:00")
    add_task("Yesterday's appointment", "2026-03-01 17:00")
    add_task("No deadline")
    complete_task(add_task("Already finished", "2026-03-02 09:00"))

    data = turn(client, "show tasks today", outcome="success")
    assert f"[ID: {today}]" in data["response"]
    assert "Today's appointment" in data["response"]
    for title in ("Tomorrow's appointment", "Yesterday's appointment",
                  "No deadline", "Already finished"):
        assert title not in data["response"]
    assert last_task(client)["id"] == today


def test_test_nlp_endpoint_does_not_execute_or_log_command(client):
    response = client.post(
        "/api/test-nlp", json={"message": "add buy milk tomorrow"}
    )
    assert response.status_code == 200
    data = response.get_json()
    assert data["original"] == "add buy milk tomorrow"
    assert data["parsed"]["intent"] == "add_task"
    assert data["parsed"]["task_title"] == "Buy milk"
    assert data["parsed"]["due_date"] == "2026-03-03 23:59"
    assert get_tasks() == []
    assert interaction_logs() == []
    assert last_task(client) is None
    assert pending_action(client) is None


@pytest.mark.parametrize("payload", [{}, {"message": ""}, {"message": 42}, []])
def test_test_nlp_rejects_invalid_input(client, payload):
    response = client.post("/api/test-nlp", json=payload)
    assert response.status_code == 400
    assert "error" in response.get_json()
    assert get_tasks() == []
    assert interaction_logs() == []


# ============================================================
# TARGET SAFETY AND MULTI-TURN EDIT OPERATIONS
# ============================================================

@pytest.mark.parametrize("verb", ["complete", "delete"])
def test_explicit_task_number_word_is_supported(client, verb):
    task_id = add_task("Buy milk")

    turn(client, f"{verb} task number {task_id}", outcome="success")

    if verb == "complete":
        assert get_task(task_id).status == "completed"
    else:
        assert get_task(task_id) is None


@pytest.mark.parametrize("message", [
    "delete task 1 and task 2",
    "rename task 1 and task 2 to New title",
    "delete that report",
    "complete 2 emails",
    "move 2 meetings to Friday",
    "don't delete task 1",
])
def test_ambiguous_or_negated_command_does_not_modify_task(client, message):
    first = add_task("First")
    second = add_task("Second")
    before = get_tasks()
    turn(client, message)
    assert get_tasks() == before
    assert get_task(first).status == "pending"
    assert get_task(second).status == "pending"
    assert pending_action(client) is None


@pytest.mark.parametrize("message", [
    "complete task 0", "delete task -1", "delete task 1.5",
    "complete task 9223372036854775808",
])
def test_invalid_id_cannot_modify_tasks(client, message):
    add_task("Keep")
    before = get_tasks()
    turn(client, message)
    assert get_tasks() == before


def test_completed_target_cannot_be_edited_or_deleted(client):
    task_id = add_task("Finished")
    complete_task(task_id)
    before = get_task(task_id)

    turn(client, f"rename task {task_id} to Changed", outcome="not_found")
    turn(client, f"delete task {task_id}", outcome="not_found")
    assert get_task(task_id) == before


def test_rename_collects_missing_id_then_title(client):
    task_id = add_task("Old")
    turn(client, "rename task", outcome="slot_prompt")
    assert pending_action(client)["slot"] == "task_id"

    turn(client, str(task_id), outcome="slot_prompt")
    assert pending_action(client)["slot"] == "new_title"

    turn(client, "Read CSS and HTML", outcome="success")
    assert get_task(task_id).title == "Read CSS and HTML"
    assert pending_action(client) is None


def test_rename_preserves_value_while_waiting_for_id(client):
    task_id = add_task("Old")
    turn(client, "rename task to Read CSS", outcome="slot_prompt")
    assert pending_action(client)["data"]["title"] == "Read CSS"

    turn(client, f"task #{task_id}", outcome="success")
    assert get_task(task_id).title == "Read CSS"
    assert pending_action(client) is None


def test_reschedule_retries_invalid_deadline_then_updates(client):
    task_id = add_task("Meeting", "2026-03-02 18:00")
    turn(client, f"reschedule task {task_id}", outcome="slot_prompt")
    assert pending_action(client)["slot"] == "new_due_date"

    turn(client, "banana", outcome="invalid_input")
    assert get_task(task_id).due_date == "2026-03-02 18:00"
    assert pending_action(client)["attempts"] == 1

    turn(client, "tomorrow at 3pm", outcome="success")
    assert get_task(task_id).title == "Meeting"
    assert get_task(task_id).due_date == "2026-03-03 15:00"
    assert pending_action(client) is None


def test_reschedule_preserves_deadline_while_waiting_for_id(client):
    task_id = add_task("Meeting")
    turn(client, "reschedule task to tomorrow", outcome="slot_prompt")
    assert pending_action(client)["data"]["due"] == "2026-03-03 23:59"

    turn(client, str(task_id), outcome="success")
    assert get_task(task_id).due_date == "2026-03-03 23:59"


def test_date_only_follow_up_keeps_title_pending(client):
    turn(client, "add", outcome="slot_prompt")
    turn(client, "tomorrow", outcome="slot_prompt")

    assert get_tasks() == []
    assert pending_action(client)["data"]["due"] == "2026-03-03 23:59"

    turn(client, "Read CSS", outcome="success")
    assert get_tasks()[0].title == "Read CSS"
    assert get_tasks()[0].due_date == "2026-03-03 23:59"


def test_follow_up_can_override_previously_supplied_date(client):
    turn(client, "add tomorrow", outcome="slot_prompt")
    turn(client, "call mom Friday", outcome="success")
    assert get_tasks()[0].title == "Call mom"
    assert get_tasks()[0].due_date == "2026-03-06 23:59"


def test_pending_id_not_found_keeps_prompt_for_retry(client):
    task_id = add_task("Keep")
    turn(client, "complete task", outcome="slot_prompt")
    turn(client, "99", outcome="not_found")
    assert pending_action(client)["attempts"] == 1

    turn(client, str(task_id), outcome="success")
    assert get_task(task_id).status == "completed"
    assert pending_action(client) is None


def test_undo_reschedule_restores_deadline(client):
    task_id = add_task("Meeting", "2026-03-02 18:00")
    turn(client, f"reschedule task {task_id} to tomorrow", outcome="success")
    turn(client, "undo", outcome="success")

    assert get_task(task_id).due_date == "2026-03-02 18:00"


# ============================================================
# EFFECTIVE INTENT, OUTCOME AND RESEARCH LOGGING
# ============================================================

def test_gui_action_logs_gui_source_and_effective_outcome(client):
    task_id = add_task("Buy milk")
    message = f"complete task {task_id}"
    turn(client, message, source="gui_button", outcome="success")

    assert interaction_logs() == [
        (message, "complete_task", "gui_button", "success")
    ]
    assert get_task(task_id).status == "completed"


@pytest.mark.parametrize("source", ["invalid_source", 7, ["gui_button"]])
def test_unrecognized_source_is_logged_as_unknown(client, source):
    turn(client, "show tasks", source=source, outcome="success")
    assert interaction_logs() == [
        ("show tasks", "show_tasks", "unknown", "success")
    ]


def test_exactly_one_log_per_valid_conversation_turn(client):
    task_id = add_task("Buy milk")

    turn(client, "complete task", outcome="slot_prompt")
    turn(client, "show tasks", outcome="success")
    turn(client, "99", outcome="not_found")
    turn(client, str(task_id), outcome="success")

    assert interaction_logs() == [
        ("complete task", "complete_task", "chat", "slot_prompt"),
        ("show tasks", "show_tasks_side_question", "chat", "success"),
        ("99", "complete_task_slot_fill", "chat", "not_found"),
        (str(task_id), "complete_task_slot_fill", "chat", "success"),
    ]


def test_fallback_is_logged(client):
    turn(client, "get milk", outcome="fallback")
    assert interaction_logs() == [
        ("get milk", "unknown_hint", "chat", "fallback")
    ]


def test_cancel_pending_is_logged(client):
    turn(client, "add", outcome="slot_prompt")
    turn(client, "cancel", outcome="cancelled")

    assert interaction_logs() == [
        ("add", "add_task", "chat", "slot_prompt"),
        ("cancel", "cancel_pending", "chat", "cancelled"),
    ]
    assert pending_action(client) is None


def test_expired_follow_up_is_logged_as_expired(client):
    add_task("Keep")
    turn(client, "complete task", outcome="slot_prompt")
    age(client, "pending", PENDING_TTL + 1)

    data = turn(client, "1", outcome="expired")

    assert data["pending_expired"] is True
    assert interaction_logs()[-1] == ("1", "unknown", "chat", "expired")
    assert len(get_tasks()) == 1


def test_successful_command_after_expiry_retains_success_outcome(client):
    turn(client, "add", outcome="slot_prompt")
    age(client, "pending", PENDING_TTL + 1)

    data = turn(client, "add buy milk", outcome="success")
    assert data["pending_expired"] is True
    assert "timed out" in data["response"]
    assert interaction_logs()[-1] == (
        "add buy milk", "add_task", "chat", "success"
    )
    assert get_tasks()[0].title == "Buy milk"


def test_logging_failure_does_not_report_committed_change_as_failed(
    client, monkeypatch
):
    def fail_logging(*args, **kwargs):
        raise sqlite3.OperationalError("Simulated logging failure")

    monkeypatch.setattr(task_routes, "log_interaction", fail_logging)
    data = turn(client, "add buy milk", outcome="success")

    assert data["logging_failed"] is True
    assert [task.title for task in get_tasks()] == ["Buy milk"]
    assert interaction_logs() == []


def test_processing_failure_returns_500_and_records_error(client, monkeypatch):
    def fail_parse(*args, **kwargs):
        raise RuntimeError("Simulated NLP failure")

    monkeypatch.setattr(task_routes, "parse_message", fail_parse)
    data = turn(client, "add buy milk", status=500, outcome="error")

    assert "Something went wrong" in data["response"]
    assert get_tasks() == []
    assert interaction_logs() == [
        ("add buy milk", "unknown", "chat", "error")
    ]


# ============================================================
# SESSION ISOLATION AND STALE REFERENCES
# ============================================================

def test_separate_clients_do_not_share_conversational_context(client):
    other = app.test_client()
    turn(client, "add buy milk", outcome="success")
    turn(client, "complete task", outcome="slot_prompt")

    assert last_task(other) is None
    assert pending_action(other) is None
    turn(other, "complete it", outcome="invalid_input")

    assert len(get_tasks()) == 1
    assert pending_action(client)["slot"] == "task_id"
    # This application deliberately uses a shared task database, even
    # though conversational sessions are separate.
    turn(client, "1", outcome="success")
    assert get_tasks() == []


def test_stale_remembered_task_cannot_be_modified(client):
    turn(client, "add buy milk", outcome="success")
    task_id = last_task(client)["id"]
    complete_task(task_id)

    turn(client, "delete it", outcome="invalid_input")

    assert last_task(client) is None
    assert get_task(task_id).status == "completed"


def test_reset_does_not_modify_tasks_or_research_logs(client):
    turn(client, "add buy milk", outcome="success")
    turn(client, "complete task", outcome="slot_prompt")
    original_tasks = get_tasks()
    original_logs = interaction_logs()

    response = client.post("/api/reset")
    assert response.status_code == 200
    assert response.get_json() == {"ok": True}
    assert last_task(client) is None
    assert pending_action(client) is None
    assert get_tasks() == original_tasks
    assert interaction_logs() == original_logs


# ============================================================
# DIRECT GUI TASK CREATION AND EDITING
# ============================================================

def gui_response(response, status, outcome):
    """Check the HTTP and JSON contracts of a direct GUI operation."""
    assert response.status_code == status, response.get_data(as_text=True)
    assert response.is_json
    data = response.get_json()
    assert data["outcome"] == outcome, data
    assert isinstance(data["response"], str)
    return data


@pytest.mark.parametrize("payload, expected_due", [
    ({"title": "Read CSS"}, None),
    ({"title": "Read CSS", "due_date": None}, None),
    ({"title": "Read CSS", "due_date": ""}, None),
    ({"title": "Read CSS", "due_date": "2026-03-03"}, "2026-03-03 23:59"),
    ({"title": "Read CSS", "due_date": "2026-03-03 15:30"}, "2026-03-03 15:30"),
])
def test_gui_create_task(client, payload, expected_due):
    gui_response(client.post("/api/tasks", json=payload), 201, "success")

    tasks = get_tasks()
    assert len(tasks) == 1
    task = tasks[0]
    assert task.title == "Read CSS"
    assert task.due_date == expected_due
    assert task.status == "pending"

    listed = client.get("/api/tasks").get_json()
    assert len(listed) == 1
    assert listed[0]["id"] == task.id
    assert listed[0]["title"] == task.title
    assert listed[0]["due_date"] == expected_due
    assert listed[0]["status"] == "pending"


def test_gui_create_preserves_literal_title(client):
    # Command words and dates in a GUI title are literal text, not NLP.
    gui_response(client.post("/api/tasks", json={
        "title": "  Show tasks today and Read CSS  "
    }), 201, "success")
    task = get_tasks()[0]
    assert task.title == "Show tasks today and Read CSS"
    assert task.due_date is None


@pytest.mark.parametrize("payload", [
    {},
    [],
    {"title": ""},
    {"title": "   "},
    {"title": None},
    {"title": 123},
    {"title": "x" * 501},
    {"title": "Read CSS", "due_date": "tomorrow"},
    {"title": "Read CSS", "due_date": "2026-02-30"},
    {"title": "Read CSS", "due_date": "2026-03-03 25:00"},
    {"title": "Read CSS", "due_date": 123},
])
def test_gui_create_rejects_invalid_input(client, payload):
    gui_response(client.post("/api/tasks", json=payload), 400, "invalid_input")
    assert get_tasks() == []
    assert interaction_logs() == []
    assert last_task(client) is None


def test_gui_create_rejects_malformed_json(client):
    response = client.post(
        "/api/tasks", data="{invalid", content_type="application/json"
    )
    gui_response(response, 400, "invalid_input")
    assert get_tasks() == []
    assert interaction_logs() == []


@pytest.mark.parametrize("payload, title, due", [
    ({"title": "Read CSS"}, "Read CSS", "2026-03-03 10:00"),
    ({"due_date": "2026-03-04"}, "Old title", "2026-03-04 23:59"),
    ({"due_date": "2026-03-04 15:30"}, "Old title", "2026-03-04 15:30"),
    ({"title": "Read CSS", "due_date": "2026-03-04 15:30"},
     "Read CSS", "2026-03-04 15:30"),
])
def test_gui_edit_task(client, payload, title, due):
    task_id = add_task("Old title", "2026-03-03 10:00")
    response = client.patch(f"/api/tasks/{task_id}", json=payload)
    gui_response(response, 200, "success")

    task = get_task(task_id)
    assert task.title == title
    assert task.due_date == due
    assert task.status == "pending"
    assert [t.id for t in get_tasks()] == [task_id]


@pytest.mark.parametrize("payload", [
    {},
    [],
    {"title": " "},
    {"title": 123},
    {"title": "x" * 501},
    {"due_date": "Friday"},
    {"due_date": "2026-03-03 99:00"},
    {"due_date": None},
    {"due_date": ""},
    {"title": "New title", "due_date": "invalid"},
])
def test_gui_edit_rejects_invalid_input_without_changes(client, payload):
    task_id = add_task("Original", "2026-03-03 10:00")
    original = get_task(task_id)

    response = client.patch(f"/api/tasks/{task_id}", json=payload)
    gui_response(response, 400, "invalid_input")

    assert get_task(task_id) == original
    assert interaction_logs() == []


def test_gui_edit_nonexistent_task(client):
    response = client.patch("/api/tasks/9999", json={"title": "New title"})
    gui_response(response, 404, "not_found")
    assert get_tasks() == []
    logs = interaction_logs()
    assert len(logs) == 1
    assert logs[0][1:] == ("edit_task", "gui_button", "not_found")


def test_gui_edit_completed_task(client):
    task_id = add_task("Already finished")
    complete_task(task_id)
    original = get_task(task_id)

    response = client.patch(f"/api/tasks/{task_id}", json={"title": "Changed"})
    gui_response(response, 404, "not_found")
    assert get_task(task_id) == original


@pytest.mark.parametrize("task_id", [0, 2**63])
def test_gui_edit_invalid_task_id(client, task_id):
    response = client.patch(f"/api/tasks/{task_id}", json={"title": "Changed"})
    gui_response(response, 400, "invalid_input")
    assert interaction_logs() == []


# ============================================================
# GUI / CHAT CONTEXT, UNDO AND RESEARCH LOGGING
# ============================================================

def test_gui_create_supports_chat_undo(client):
    gui_response(client.post("/api/tasks", json={"title": "Buy milk"}),
                 201, "success")
    task_id = get_tasks()[0].id

    turn(client, "undo", outcome="success")
    assert get_task(task_id) is None
    assert last_task(client) is None


def test_gui_edit_supports_chat_undo(client):
    task_id = add_task("Original", "2026-03-03 10:00")
    original = get_task(task_id)

    gui_response(client.patch(f"/api/tasks/{task_id}", json={
        "title": "Edited",
        "due_date": "2026-03-04 15:00",
    }), 200, "success")

    turn(client, "undo", outcome="success")
    assert get_task(task_id) == original


def test_gui_create_clears_pending_and_sets_last_task(client):
    turn(client, "add", outcome="slot_prompt")
    assert pending_action(client) is not None

    gui_response(client.post("/api/tasks", json={"title": "Buy milk"}),
                 201, "success")
    task_id = get_tasks()[0].id

    assert pending_action(client) is None
    assert last_task(client)["id"] == task_id
    turn(client, "complete it", outcome="success")
    assert get_task(task_id).status == "completed"


def test_gui_edit_clears_pending_and_updates_last_task(client):
    task_id = add_task("Original")
    turn(client, "delete task", outcome="slot_prompt")
    assert pending_action(client) is not None

    gui_response(client.patch(f"/api/tasks/{task_id}", json={
        "title": "Read CSS",
    }), 200, "success")

    assert pending_action(client) is None
    assert last_task(client)["id"] == task_id
    assert last_task(client)["title"] == "Read CSS"


def test_invalid_gui_request_preserves_pending_action(client):
    turn(client, "add", outcome="slot_prompt")
    before = pending_action(client)
    logs_before = interaction_logs()

    gui_response(client.post("/api/tasks", json={"title": ""}),
                 400, "invalid_input")

    assert pending_action(client) == before
    assert interaction_logs() == logs_before
    assert get_tasks() == []


def test_gui_interactions_are_logged_separately_from_chat(client):
    gui_response(client.post("/api/tasks", json={
        "title": "  Read CSS  ",
        "due_date": "2026-03-03",
    }), 201, "success")
    task_id = get_tasks()[0].id

    gui_response(client.patch(f"/api/tasks/{task_id}", json={
        "title": "Read JavaScript",
    }), 200, "success")
    turn(client, "show tasks", outcome="success")

    logs = interaction_logs()
    assert len(logs) == 3
    assert logs[0][1:] == ("add_task", "gui_button", "success")
    assert json.loads(logs[0][0]) == {
        "title": "Read CSS",
        "due_date": "2026-03-03 23:59",
    }
    assert logs[1][1:] == ("edit_task", "gui_button", "success")
    assert json.loads(logs[1][0]) == {
        "task_id": task_id, "title": "Read JavaScript"
    }
    assert logs[2] == ("show tasks", "show_tasks", "chat", "success")


def test_gui_operations_do_not_use_nlp(client, monkeypatch):
    def fail_nlp(*args, **kwargs):
        raise AssertionError("GUI operation must not invoke NLP")

    monkeypatch.setattr(task_routes, "parse_message", fail_nlp)
    gui_response(client.post("/api/tasks", json={"title": "Read CSS"}),
                 201, "success")
    task_id = get_tasks()[0].id
    gui_response(client.patch(f"/api/tasks/{task_id}", json={
        "title": "Read JavaScript"
    }), 200, "success")
    assert get_task(task_id).title == "Read JavaScript"


def test_gui_create_processing_failure(client, monkeypatch):
    def fail_add(*args, **kwargs):
        raise sqlite3.OperationalError("Simulated database failure")

    monkeypatch.setattr(task_routes, "add_task", fail_add)
    gui_response(client.post("/api/tasks", json={"title": "Read CSS"}),
                 500, "error")
    assert get_tasks() == []
    logs = interaction_logs()
    assert len(logs) == 1
    assert logs[0][1:] == ("add_task", "gui_button", "error")


def test_gui_edit_processing_failure(client, monkeypatch):
    task_id = add_task("Original")
    original = get_task(task_id)

    def fail_update(*args, **kwargs):
        raise sqlite3.OperationalError("Simulated database failure")

    monkeypatch.setattr(task_routes, "update_task", fail_update)
    gui_response(client.patch(f"/api/tasks/{task_id}", json={
        "title": "Changed"
    }), 500, "error")
    assert get_task(task_id) == original
    logs = interaction_logs()
    assert len(logs) == 1
    assert logs[0][1:] == ("edit_task", "gui_button", "error")


def test_gui_logging_failure_preserves_created_task(client, monkeypatch):
    def fail_logging(*args, **kwargs):
        raise sqlite3.OperationalError("Simulated logging failure")

    monkeypatch.setattr(task_routes, "log_interaction", fail_logging)
    data = gui_response(client.post("/api/tasks", json={
        "title": "Read CSS"
    }), 201, "success")

    assert data["logging_failed"] is True
    assert [t.title for t in get_tasks()] == ["Read CSS"]
    assert interaction_logs() == []
