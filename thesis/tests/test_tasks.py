import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from dataclasses import asdict

import pytest
import database
from services.task_service import (
    add_task, get_tasks, complete_task, delete_task, log_interaction,
    search_tasks, update_task, get_task, restore_task
)


@pytest.fixture(autouse=True)
def use_test_db(tmp_path, monkeypatch):
    """Each test gets a fresh temporary database."""
    test_db = str(tmp_path / "test.db")
    monkeypatch.setattr(database, "DB_PATH", test_db)
    database.init_db()


# --- add / get ---

def test_add_and_get_task():
    add_task("Buy milk")
    tasks = get_tasks()
    assert len(tasks) == 1
    assert tasks[0].title == "Buy milk"


def test_add_task_returns_id():
    new_id = add_task("Buy milk")
    assert new_id == get_tasks()[0].id


def test_add_task_with_due_date():
    add_task("Dentist", due_date="2025-12-01 10:00")
    tasks = get_tasks()
    assert tasks[0].due_date == "2025-12-01 10:00"


def test_multiple_tasks_ordered():
    add_task("First task")
    add_task("Second task")
    tasks = get_tasks()
    assert len(tasks) == 2
    assert tasks[0].title == "Second task"  # ORDER BY id DESC


# --- complete ---

def test_complete_task():
    add_task("Read book")
    task_id = get_tasks()[0].id
    assert complete_task(task_id) is True
    assert get_tasks() == []


def test_complete_nonexistent_task():
    assert complete_task(9999) is False


def test_complete_twice_fails_second_time():
    add_task("Once only")
    task_id = get_tasks()[0].id
    assert complete_task(task_id) is True
    assert complete_task(task_id) is False


# --- delete ---

def test_delete_task():
    add_task("Go running")
    task_id = get_tasks()[0].id
    assert delete_task(task_id) is True
    assert get_tasks() == []


def test_delete_nonexistent_task():
    assert delete_task(9999) is False


def test_delete_completed_task_fails():
    add_task("Already done")
    task_id = get_tasks()[0].id
    complete_task(task_id)
    assert delete_task(task_id) is False


# --- search ---

def test_search_tasks():
    add_task("Book dentist appointment")
    add_task("Buy milk")
    results = search_tasks("dentist")
    assert len(results) == 1
    assert results[0].title == "Book dentist appointment"


def test_search_no_match():
    add_task("Buy milk")
    assert search_tasks("zebra") == []


def test_search_is_case_insensitive():
    add_task("Book Dentist")
    assert len(search_tasks("dentist")) == 1


def test_search_ignores_completed_tasks():
    add_task("Book dentist")
    complete_task(get_tasks()[0].id)
    assert search_tasks("dentist") == []


# --- update ---

def test_update_title():
    add_task("Old title")
    task_id = get_tasks()[0].id
    assert update_task(task_id, title="New title") is True
    assert get_tasks()[0].title == "New title"


def test_update_due_date_keeps_title():
    add_task("Dentist")
    task_id = get_tasks()[0].id
    assert update_task(task_id, due_date="2026-12-01 10:00") is True
    task = get_tasks()[0]
    assert task.title == "Dentist"
    assert task.due_date == "2026-12-01 10:00"


def test_update_nonexistent():
    assert update_task(9999, title="X") is False


def test_update_nothing():
    add_task("Keep")
    assert update_task(get_tasks()[0].id) is False


def test_update_completed_task_fails():
    add_task("Finished")
    task_id = get_tasks()[0].id
    complete_task(task_id)
    assert update_task(task_id, title="Changed") is False


# --- get_task ---

def test_get_task_returns_task():
    add_task("Find me")
    task_id = get_tasks()[0].id
    task = get_task(task_id)
    assert task.title == "Find me"
    assert task.status == "pending"


def test_get_task_includes_completed():
    add_task("Done already")
    task_id = get_tasks()[0].id
    complete_task(task_id)
    assert get_task(task_id).status == "completed"


def test_get_task_missing():
    assert get_task(9999) is None


# --- restore (used by undo) ---

def test_restore_deleted_task():
    add_task("Keep me", due_date="2026-12-01 10:00")
    original = get_tasks()[0]
    snap = asdict(get_task(original.id))

    delete_task(original.id)
    assert get_tasks() == []

    restore_task(snap)
    restored = get_tasks()[0]
    assert restored.id == original.id
    assert restored.title == "Keep me"
    assert restored.due_date == "2026-12-01 10:00"


def test_restore_reverts_completion():
    add_task("Finish me")
    task_id = get_tasks()[0].id
    snap = asdict(get_task(task_id))

    complete_task(task_id)
    assert get_tasks() == []

    restore_task(snap)
    assert get_tasks()[0].title == "Finish me"


def test_restore_reverts_edit():
    add_task("Old title")
    task_id = get_tasks()[0].id
    snap = asdict(get_task(task_id))

    update_task(task_id, title="New title")
    restore_task(snap)
    assert get_tasks()[0].title == "Old title"


# --- logging ---

def test_log_interaction_is_saved():
    log_interaction("show tasks", "show_tasks")
    with database.get_connection() as conn:
        rows = conn.execute("SELECT user_input, detected_intent FROM logs").fetchall()
    assert len(rows) == 1
    assert rows[0]["user_input"] == "show tasks"
    assert rows[0]["detected_intent"] == "show_tasks"