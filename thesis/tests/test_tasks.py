"""Integration tests for the task service and its SQLite database."""

import sqlite3
import sys
from dataclasses import asdict
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import database
from models.task import Task
from services.task_service import (
    add_task,
    get_tasks,
    complete_task,
    delete_task,
    log_interaction,
    search_tasks,
    update_task,
    get_task,
    restore_task,
)


@pytest.fixture(autouse=True)
def use_test_db(tmp_path, monkeypatch):
    """Give every test its own database; never write to database.db."""
    test_db = str(tmp_path / "test.db")
    monkeypatch.setattr(database, "DB_PATH", test_db)
    database.init_db()


# ============================================================
# ADD AND LIST TASKS
# ============================================================

def test_empty_database_has_no_pending_tasks():
    assert get_tasks() == []


def test_add_and_get_task():
    task_id = add_task("Buy milk")

    assert get_tasks() == [
        Task(id=task_id, title="Buy milk", due_date=None, status="pending")
    ]


def test_add_task_returns_unique_integer_id():
    first = add_task("First")
    second = add_task("Second")

    assert type(first) is int
    assert type(second) is int
    assert 0 < first < second
    assert get_task(first).id == first
    assert get_task(second).id == second


def test_add_task_with_due_date():
    task_id = add_task("Dentist", due_date="2026-12-01 10:00")

    assert get_task(task_id).due_date == "2026-12-01 10:00"


def test_add_task_trims_title_and_preserves_case():
    task_id = add_task("  Read CSS and HTML  ")

    assert get_task(task_id).title == "Read CSS and HTML"


@pytest.mark.parametrize("title", ["", "   ", "\t\n"])
def test_add_rejects_empty_title(title):
    with pytest.raises(ValueError, match="Task title cannot be empty"):
        add_task(title)

    assert get_tasks() == []


def test_multiple_tasks_ordered_newest_first():
    first = add_task("First")
    second = add_task("Second")
    third = add_task("Third")

    assert [task.id for task in get_tasks()] == [third, second, first]


def test_title_with_quotes_is_stored_literally():
    title = "Read O'Reilly; review SQL"
    task_id = add_task(title)

    assert get_task(task_id).title == title


# ============================================================
# COMPLETE TASKS
# ============================================================

def test_complete_task():
    task_id = add_task("Read book")

    assert complete_task(task_id) is True
    assert get_tasks() == []
    assert get_task(task_id).status == "completed"


def test_complete_nonexistent_task():
    assert complete_task(9999) is False


def test_complete_twice_fails_second_time():
    task_id = add_task("Once only")

    assert complete_task(task_id) is True
    assert complete_task(task_id) is False


def test_complete_only_changes_selected_task():
    first = add_task("First")
    second = add_task("Second")

    assert complete_task(first) is True
    assert get_task(first).status == "completed"
    assert get_tasks() == [get_task(second)]


# ============================================================
# DELETE TASKS
# ============================================================

def test_delete_task():
    task_id = add_task("Go running")

    assert delete_task(task_id) is True
    assert get_task(task_id) is None
    assert get_tasks() == []


def test_delete_nonexistent_task():
    assert delete_task(9999) is False


def test_delete_completed_task_fails():
    task_id = add_task("Already done")
    complete_task(task_id)

    assert delete_task(task_id) is False
    assert get_task(task_id).status == "completed"


def test_delete_only_removes_selected_task():
    first = add_task("First")
    second = add_task("Second")

    assert delete_task(first) is True
    assert get_task(first) is None
    assert get_tasks() == [get_task(second)]


# ============================================================
# SEARCH TASKS
# ============================================================

def test_search_tasks():
    task_id = add_task("Book dentist appointment")
    add_task("Buy milk")

    assert search_tasks("dentist") == [get_task(task_id)]


def test_search_no_match():
    add_task("Buy milk")

    assert search_tasks("zebra") == []


def test_search_is_case_insensitive_for_english_letters():
    task_id = add_task("Book Dentist")

    assert search_tasks("dentist") == [get_task(task_id)]


def test_search_ignores_completed_tasks():
    pending = add_task("Book dentist")
    completed = add_task("Call dentist")
    complete_task(completed)

    assert search_tasks("dentist") == [get_task(pending)]


def test_search_trims_query():
    task_id = add_task("Book dentist")

    assert search_tasks("  dentist  ") == [get_task(task_id)]


@pytest.mark.parametrize("query", ["", "   ", "\t\n"])
def test_empty_search_returns_no_results(query):
    add_task("Buy milk")

    assert search_tasks(query) == []


@pytest.mark.parametrize("query, literal_title, distractor", [
    ("%", "Finish 100% of report", "Finish 100 tasks"),
    ("_", "Read file_name", "Read fileXname"),
    ("!", "Important!", "Important"),
    ("%_!", "Read %_! literally", "Read XYZ literally"),
])
def test_search_treats_wildcards_as_literals(query, literal_title, distractor):
    matching = add_task(literal_title)
    add_task(distractor)

    assert search_tasks(query) == [get_task(matching)]


def test_search_results_ordered_newest_first():
    first = add_task("Read chapter one")
    second = add_task("Read chapter two")
    add_task("Buy milk")

    assert [task.id for task in search_tasks("read")] == [second, first]


def test_search_treats_sql_like_text_as_data():
    query = "' OR 1=1 --"
    matching = add_task("Study SQL example " + query)
    unrelated = add_task("Unrelated task")

    assert search_tasks(query) == [get_task(matching)]
    assert get_task(unrelated) is not None


# ============================================================
# UPDATE TASKS
# ============================================================

def test_update_title_preserves_deadline_and_status():
    task_id = add_task("Old title", "2026-12-01 10:00")

    assert update_task(task_id, title="New title") is True
    assert get_task(task_id) == Task(
        id=task_id,
        title="New title",
        due_date="2026-12-01 10:00",
        status="pending",
    )


def test_update_due_date_keeps_title():
    task_id = add_task("Dentist")

    assert update_task(task_id, due_date="2026-12-01 10:00") is True
    assert get_task(task_id).title == "Dentist"
    assert get_task(task_id).due_date == "2026-12-01 10:00"


def test_update_title_and_due_date_together():
    task_id = add_task("Old title", "2026-12-01 10:00")

    assert update_task(
        task_id, title="Read CSS", due_date="2026-12-02 15:00"
    ) is True
    assert get_task(task_id) == Task(
        id=task_id,
        title="Read CSS",
        due_date="2026-12-02 15:00",
        status="pending",
    )


def test_update_trims_title_and_preserves_case():
    task_id = add_task("Old")

    assert update_task(task_id, title="  Read CSS  ") is True
    assert get_task(task_id).title == "Read CSS"


@pytest.mark.parametrize("title", ["", "   ", "\t\n"])
def test_update_rejects_empty_title_without_changing_task(title):
    task_id = add_task("Keep me", "2026-12-01 10:00")
    original = get_task(task_id)

    with pytest.raises(ValueError, match="Task title cannot be empty"):
        update_task(task_id, title=title, due_date="2026-12-02 15:00")

    assert get_task(task_id) == original


def test_update_nonexistent():
    assert update_task(9999, title="X") is False


def test_update_nothing():
    task_id = add_task("Keep", "2026-12-01 10:00")
    original = get_task(task_id)

    assert update_task(task_id) is False
    assert get_task(task_id) == original


def test_update_completed_task_fails():
    task_id = add_task("Finished")
    complete_task(task_id)
    original = get_task(task_id)

    assert update_task(task_id, title="Changed") is False
    assert get_task(task_id) == original


def test_update_does_not_change_other_tasks():
    first = add_task("First")
    second = add_task("Second")
    original = get_task(second)

    assert update_task(first, title="Changed") is True
    assert get_task(second) == original


# ============================================================
# GET INDIVIDUAL TASK
# ============================================================

def test_get_task_returns_task():
    task_id = add_task("Find me")
    task = get_task(task_id)

    assert isinstance(task, Task)
    assert task.id == task_id
    assert task.title == "Find me"
    assert task.due_date is None
    assert task.status == "pending"


def test_get_task_includes_completed():
    task_id = add_task("Done already")
    complete_task(task_id)

    assert get_task(task_id).status == "completed"


def test_get_task_missing():
    assert get_task(9999) is None


# ============================================================
# RESTORE TASK SNAPSHOTS (UNDO)
# ============================================================

def test_restore_deleted_task():
    task_id = add_task("Keep me", "2026-12-01 10:00")
    original = get_task(task_id)
    delete_task(task_id)
    assert get_task(task_id) is None

    restore_task(asdict(original))

    assert get_task(task_id) == original
    assert get_tasks() == [original]


def test_restore_reverts_completion():
    task_id = add_task("Finish me", "2026-12-01 10:00")
    original = get_task(task_id)
    complete_task(task_id)
    assert get_tasks() == []

    restore_task(asdict(original))

    assert get_task(task_id) == original
    assert get_tasks() == [original]


def test_restore_reverts_edit():
    task_id = add_task("Old title", "2026-12-01 10:00")
    original = get_task(task_id)
    update_task(task_id, title="New title", due_date="2026-12-03 15:00")

    restore_task(asdict(original))

    assert get_task(task_id) == original


def test_restore_snapshot_can_recover_absent_deadline():
    task_id = add_task("No deadline")
    original = get_task(task_id)
    update_task(task_id, due_date="2026-12-01 10:00")

    restore_task(asdict(original))

    assert get_task(task_id) == original
    assert get_task(task_id).due_date is None


def test_restore_twice_does_not_create_duplicates():
    task_id = add_task("Keep me")
    original = get_task(task_id)
    snapshot = asdict(original)
    delete_task(task_id)

    restore_task(snapshot)
    restore_task(snapshot)

    assert get_tasks() == [original]


def test_restore_preserves_unrelated_tasks_and_new_ids():
    first = add_task("Restore me")
    original = get_task(first)
    second = add_task("Leave me alone")
    unrelated = get_task(second)
    delete_task(first)

    restore_task(asdict(original))
    third = add_task("New task")

    assert get_task(first) == original
    assert get_task(second) == unrelated
    assert third > second
    assert [task.id for task in get_tasks()] == [third, second, first]


# ============================================================
# RESEARCH LOGGING
# ============================================================

def test_log_interaction_defaults_are_saved():
    log_interaction("show tasks", "show_tasks")

    with database.get_connection() as conn:
        row = conn.execute("""
            SELECT user_input, detected_intent, input_method,
                   outcome, timestamp
            FROM logs
        """).fetchone()

    assert row["user_input"] == "show tasks"
    assert row["detected_intent"] == "show_tasks"
    assert row["input_method"] == "chat"
    assert row["outcome"] is None
    assert row["timestamp"] is not None


@pytest.mark.parametrize("message, intent, method, outcome", [
    ("add buy milk", "add_task", "chat", "success"),
    ("complete task 1", "complete_task", "gui_button", "success"),
    ("delete task 999", "delete_task", "chat", "not_found"),
    ("add", "add_task", "chat", "slot_prompt"),
    ("unrecognized phrase", "unknown_hint", "chat", "fallback"),
    ("2", "complete_task_slot_fill", "chat", "success"),
])
def test_log_interaction_records_all_research_fields(
    message, intent, method, outcome
):
    log_interaction(message, intent, method, outcome)

    with database.get_connection() as conn:
        rows = conn.execute("""
            SELECT user_input, detected_intent, input_method, outcome
            FROM logs
        """).fetchall()

    assert [tuple(row) for row in rows] == [(message, intent, method, outcome)]


def test_interaction_logging_appends_records():
    log_interaction("show tasks", "show_tasks")
    log_interaction("complete task 1", "complete_task", "gui_button", "success")

    with database.get_connection() as conn:
        rows = conn.execute("""
            SELECT user_input, input_method FROM logs ORDER BY id
        """).fetchall()

    assert [tuple(row) for row in rows] == [
        ("show tasks", "chat"),
        ("complete task 1", "gui_button"),
    ]


# ============================================================
# DATABASE INTEGRITY AND MIGRATIONS
# ============================================================

def test_database_initialization_is_idempotent():
    task_id = add_task("Existing task")
    original = get_task(task_id)
    log_interaction("show tasks", "show_tasks")

    database.init_db()
    database.init_db()

    assert get_task(task_id) == original
    with database.get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM logs").fetchone()[0] == 1


def test_database_rolls_back_failed_transaction():
    with pytest.raises(RuntimeError, match="Simulated failure"):
        with database.get_connection() as conn:
            conn.execute(
                "INSERT INTO tasks (title) VALUES (?)", ("Rollback me",)
            )
            raise RuntimeError("Simulated failure")

    assert get_tasks() == []


def test_database_rejects_invalid_status():
    task_id = add_task("Keep pending")

    with pytest.raises(sqlite3.IntegrityError):
        with database.get_connection() as conn:
            conn.execute(
                "UPDATE tasks SET status = ? WHERE id = ?",
                ("invalid", task_id),
            )

    assert get_task(task_id).status == "pending"


@pytest.mark.parametrize("existing_columns", [
    (),
    ("input_method",),
    ("outcome",),
])
def test_database_migrates_legacy_logs_without_data_loss(
    tmp_path, monkeypatch, existing_columns
):
    legacy_db = str(tmp_path / "legacy.db")
    monkeypatch.setattr(database, "DB_PATH", legacy_db)

    # Re-create the schema used before research logging was introduced.
    with database.get_connection() as conn:
        conn.execute("""
            CREATE TABLE tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                due_date TEXT,
                status TEXT DEFAULT 'pending'
                CHECK(status IN ('pending', 'completed'))
            )
        """)
        conn.execute("""
            CREATE TABLE logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_input TEXT NOT NULL,
                detected_intent TEXT NOT NULL,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute(
            "INSERT INTO tasks (title, due_date) VALUES (?, ?)",
            ("Existing task", "2026-12-01 10:00"),
        )
        conn.execute("""
            INSERT INTO logs (user_input, detected_intent, timestamp)
            VALUES (?, ?, ?)
        """, ("show tasks", "show_tasks", "2026-12-01 09:00:00"))

        # Also cover a database with only one previously added column.
        for column in existing_columns:
            conn.execute(f"ALTER TABLE logs ADD COLUMN {column} TEXT")

            value = "chat" if column == "input_method" else "success"
            conn.execute(f"UPDATE logs SET {column} = ?", (value,))

    database.init_db()
    database.init_db()

    assert get_tasks() == [
        Task(1, "Existing task", "2026-12-01 10:00", "pending")
    ]

    with database.get_connection() as conn:
        names = {
            row["name"] for row in conn.execute("PRAGMA table_info(logs)")
        }
        assert {"input_method", "outcome"} <= names

        rows = conn.execute("SELECT * FROM logs ORDER BY id").fetchall()
        assert len(rows) == 1
        assert rows[0]["id"] == 1
        assert rows[0]["user_input"] == "show tasks"
        assert rows[0]["detected_intent"] == "show_tasks"
        assert rows[0]["timestamp"] == "2026-12-01 09:00:00"
        assert rows[0]["input_method"] == (
            "chat" if "input_method" in existing_columns else None
        )
        assert rows[0]["outcome"] == (
            "success" if "outcome" in existing_columns else None
        )

    # New interactions must still be writable after the migration.
    log_interaction("delete task 2", "delete_task", "gui_button", "not_found")

    with database.get_connection() as conn:
        rows = conn.execute("""
            SELECT user_input, input_method, outcome FROM logs
            ORDER BY id
        """).fetchall()

    assert len(rows) == 2
    assert tuple(rows[1]) == ("delete task 2", "gui_button", "not_found")
