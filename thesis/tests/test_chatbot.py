"""Regression tests for the English task-assistant NLP engine."""

import sys
from datetime import datetime
from pathlib import Path

import pytest

# Make the thesis directory importable when pytest runs from the repo root.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import chatbot.chatbot_engine as engine
from chatbot.chatbot_engine import (
    extract_task_details,
    extract_task_id,
    is_pure_command,
    parse_due_date,
    parse_message,
    refers_to_previous,
)


@pytest.fixture(autouse=True)
def freeze_clock(monkeypatch):
    """Use a fixed Monday so relative-date tests are reproducible."""
    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 3, 2, 10, 30, tzinfo=tz)

    monkeypatch.setattr(engine, "datetime", FixedDateTime)


# INTENT RECOGNITION AND COLLISIONS

@pytest.mark.parametrize("message, expected", [
    ("how many tasks do I have", "count_tasks"),
    ("count pending tasks", "count_tasks"),
    ("complete task number 3", "complete_task"),
    ("how do I add a task", "help"),
    ("what tasks do I have today", "tasks_today"),
    ("show tasks today", "tasks_today"),
    ("show overdue tasks", "show_overdue"),
    ("complete task 2 today", "complete_task"),
    ("task 2 is done", "complete_task"),
    ("hey show tasks", "show_tasks"),
    ("list tasks", "show_tasks"),
    ("find dentist", "search_tasks"),
    ("help", "help"),
    ("hello there", "greeting"),
    ("add study guide tomorrow", "add_task"),
    ("remind me to find my keys", "add_task"),
    ("add delete old files", "add_task"),
    ("remind me to finish the report", "add_task"),
    ("remind me to undo the changes", "add_task"),
    ("add count the tasks", "add_task"),
    ("I need to call the doctor", "add_task"),
    ("I need to finish the report", "add_task"),
    ("I want to see my tasks", "show_tasks"),
    ("I need to change the oil", "add_task"),
    ("I need to call the doctor today", "add_task"),
    ("I want to delete it", "delete_task"),
    ("rename task 2 to buy vegetables", "edit_task"),
    ("rename task 2 to finish report", "edit_task"),
    ("reschedule task 3 to tomorrow", "edit_task"),
    ("undo", "undo"),
    ("undo delete task 2", "undo"),
    ("how do I undo", "help"),
    ("get milk", "unknown_hint"),
    ("I have a dentist appointment tomorrow", "unknown_hint"),
    ("move my meeting to 3pm", "unknown_hint"),
    ("move 2 meetings to Friday", "unknown_hint"),
    ("change the report to 5 pages", "unknown_hint"),
    ("complete it", "complete_task"),
    ("delete that", "delete_task"),
    ("mark it as done", "complete_task"),
    ("complete the last task", "complete_task"),
    ("delete the previous task", "delete_task"),
    ("rename it to buy bread", "edit_task"),
    ("reschedule that to friday", "edit_task"),
    ("reschedule it to tomorrow at 3pm", "edit_task"),
    ("I need to finish that report", "add_task"),
    ("remind me to call him about it", "add_task"),
    ("cancel that", "unknown_hint"),
    ("delete that report", "unknown_hint"),
    ("complete that assignment", "unknown_hint"),
    ("don't delete task 2", "negated_command"),
    ("do not complete it", "negated_command"),
    ("never undo", "negated_command"),
    ("add do not delete the folder", "add_task"),
])
def test_intent_collisions(message, expected):
    assert parse_message(message)["intent"] == expected


# ADD TASK: TITLE AND DEADLINE EXTRACTION

@pytest.mark.parametrize("message, title", [
    ("add buy groceries", "Buy groceries"),
    ("remind me to call mom", "Call mom"),
    ("I need to call the doctor", "Call the doctor"),
    ("add read CSS and HTML", "Read CSS and HTML"),
    ("add buy a gift for mom", "Buy a gift for mom"),
    ("add check in with doctor", "Check in with doctor"),
    ("add make grocery list", "Make grocery list"),
    ("add delete old files", "Delete old files"),
    ("please add a task called Read SQL", "Read SQL"),
])
def test_add_task_title(message, title):
    result = parse_message(message)

    assert result["intent"] == "add_task"
    assert result["task_title"] == title
    assert result["due_date"] is None
    assert result["task_id"] is None
    assert result["refers_back"] is False


@pytest.mark.parametrize("message, title, due", [
    ("add dentist appointment tomorrow", "Dentist appointment",
     "2026-03-03 23:59"),
    ("schedule meeting tomorrow", "Meeting", "2026-03-03 23:59"),
    ("add study guide tomorrow", "Study guide", "2026-03-03 23:59"),
    ("add call mom today", "Call mom", "2026-03-02 23:59"),
    ("add read CSS tomorrow at 3pm", "Read CSS", "2026-03-03 15:00"),
    ("remind me to call mom in 2 hours", "Call mom", "2026-03-02 12:30"),
])
def test_add_task_with_date(message, title, due):
    result = parse_message(message)

    assert result["intent"] == "add_task"
    assert result["task_title"] == title
    assert result["due_date"] == due


@pytest.mark.parametrize("message", ["add", "add a task", "remind me"])
def test_add_task_without_title(message):
    result = parse_message(message)

    assert result["intent"] == "add_task"
    assert result["task_title"] is None
    assert result["due_date"] is None


def test_add_task_with_date_but_no_title():
    result = parse_message("add a task tomorrow")

    assert result["intent"] == "add_task"
    assert result["task_title"] is None
    assert result["due_date"] == "2026-03-03 23:59"


# TARGET EXTRACTION: COMPLETE AND DELETE

@pytest.mark.parametrize("message, intent, task_id", [
    ("complete task 3", "complete_task", 3),
    ("complete task number 3", "complete_task", 3),
    ("I finished task 2", "complete_task", 2),
    ("task 2 is done", "complete_task", 2),
    ("complete task 2 today", "complete_task", 2),
    ("delete task #4", "delete_task", 4),
    ("delete task 12", "delete_task", 12),
    ("delete task", "delete_task", None),
    ("complete task", "complete_task", None),
    ("complete task one", "complete_task", None),
])
def test_task_target(message, intent, task_id):
    result = parse_message(message)

    assert result["intent"] == intent
    assert result["task_id"] == task_id
    assert result["refers_back"] is False


@pytest.mark.parametrize("message", [
    "delete task 0",
    "delete task -2",
    "delete task 2.5",
    "delete task 2,000",
    "delete task 9223372036854775808",
    "delete task 2 and task 3",
    "complete task 2 or task 3",
    "rename task 2 and task 3 to New title",
])
def test_invalid_or_multiple_targets_do_not_select_task(message):
    result = parse_message(message)

    assert result["task_id"] is None
    assert result["refers_back"] is False


@pytest.mark.parametrize("message, expected", [
    ("task 3", 3),
    ("#3", 3),
    ("complete task 3", 3),
    ("delete task 9223372036854775807", 9223372036854775807),
    ("reschedule it to tomorrow at 3pm", None),
    ("rename task 2 to task 9", 2),
    ("delete task -2", None),
    ("delete task 2.5", None),
    ("task 2 and task 3", None),
])
def test_extract_task_id(message, expected):
    assert extract_task_id(message) == expected


# SEARCH

@pytest.mark.parametrize("message, keyword", [
    ("find dentist", "dentist"),
    ("search for tasks containing Read CSS", "Read CSS"),
    ("find my keys", "my keys"),
    ("find 100%_!", "100%_!"),
    ("find", None),
])
def test_search_extracts_keyword(message, keyword):
    result = parse_message(message)

    assert result["intent"] == "search_tasks"
    assert result["task_title"] == keyword
    assert result["task_id"] is None


# EDIT TASK: TITLE VS DEADLINE

@pytest.mark.parametrize("message, task_id, title", [
    ("rename task 2 to buy vegetables", 2, "Buy vegetables"),
    ("rename task 2 to Read CSS", 2, "Read CSS"),
    ("rename task 2 to May", 2, "May"),
    ("rename 2 to Finish report", 2, "Finish report"),
    ("rename task 2 to task 9", 2, "Task 9"),
    ("update task 2: buy milk", 2, "Buy milk"),
    ("rename task 2", 2, None),
    ("rename task to Buy bread", None, "Buy bread"),
])
def test_edit_title(message, task_id, title):
    result = parse_message(message)

    assert result["intent"] == "edit_task"
    assert result["task_id"] == task_id
    assert result["edit_field"] == "title"
    assert result["task_title"] == title
    assert result["due_date"] is None
    assert result["refers_back"] is False


@pytest.mark.parametrize("message, task_id, due", [
    ("reschedule task 3 to tomorrow", 3, "2026-03-03 23:59"),
    ("change task 2 to tomorrow", 2, "2026-03-03 23:59"),
    ("reschedule task 2 friday", 2, "2026-03-06 23:59"),
    ("update task 2 due date to friday", 2, "2026-03-06 23:59"),
    ("reschedule task 2 to tomorrow at 3pm", 2, "2026-03-03 15:00"),
    ("reschedule task 2 in 2 hours", 2, "2026-03-02 12:30"),
    ("reschedule task 2", 2, None),
    ("reschedule task 2 to not a date", 2, None),
    ("reschedule task to tomorrow", None, "2026-03-03 23:59"),
])
def test_edit_deadline(message, task_id, due):
    result = parse_message(message)

    assert result["intent"] == "edit_task"
    assert result["task_id"] == task_id
    assert result["edit_field"] == "due_date"
    assert result["due_date"] == due
    assert result["task_title"] is None
    assert result["refers_back"] is False


# CONTEXTUAL REFERENCE EXTRACTION (NOT FLASK SESSION STATE)

@pytest.mark.parametrize("message, intent", [
    ("complete it", "complete_task"),
    ("delete that", "delete_task"),
    ("mark it as done", "complete_task"),
    ("complete the last task", "complete_task"),
    ("delete the previous task", "delete_task"),
    ("complete the task I just added", "complete_task"),
    ("rename it to buy bread", "edit_task"),
    ("reschedule that to friday", "edit_task"),
    ("reschedule it to tomorrow at 3pm", "edit_task"),
])
def test_reference_sets_flag_without_id(message, intent):
    result = parse_message(message)

    assert result["intent"] == intent
    assert result["refers_back"] is True
    assert result["task_id"] is None


def test_reference_with_time_does_not_extract_time_as_id():
    result = parse_message("reschedule it to tomorrow at 3pm")

    assert result["task_id"] is None
    assert result["refers_back"] is True
    assert result["due_date"] == "2026-03-03 15:00"
    assert result["edit_field"] == "due_date"


@pytest.mark.parametrize("message, expected", [
    ("it", True),
    ("that", True),
    ("this one", True),
    ("the last task", True),
    ("complete it", True),
    ("delete that report", False),
    ("complete this assignment", False),
    ("delete tasks from last week", False),
    ("complete task 3", False),
    ("remind me to call him about it", False),
])
def test_refers_to_previous(message, expected):
    assert refers_to_previous(message) is expected


# SHARED EXTRACTION HELPERS

@pytest.mark.parametrize("text, expected", [
    ("today", "2026-03-02 23:59"),
    ("tomorrow", "2026-03-03 23:59"),
    ("Friday", "2026-03-06 23:59"),
    ("tomorrow at 3 PM", "2026-03-03 15:00"),
    ("in 2 hours", "2026-03-02 12:30"),
    ("not a date", None),
    ("5", None),
    ("", None),
    (None, None),
])
def test_parse_due_date(text, expected):
    assert parse_due_date(text) == expected


@pytest.mark.parametrize("text, title, due", [
    ("call mom tomorrow", "Call mom", "2026-03-03 23:59"),
    ("read CSS tomorrow at 3 PM", "Read CSS", "2026-03-03 15:00"),
    ("add ingredients", "Add ingredients", None),
    ("tomorrow", None, "2026-03-03 23:59"),
    ("buy a gift for mom", "Buy a gift for mom", None),
])
def test_extract_task_details_follow_up(text, title, due):
    assert extract_task_details(text, strip_command=False) == (title, due)


# COMMAND CLASSIFICATION DURING SLOT-FILLING

@pytest.mark.parametrize("text, expected", [
    ("show tasks", True),
    ("how many tasks do I have", True),
    ("undo", True),
    ("complete task 2", True),
    ("rename task 2", True),
    ("reschedule task 2", True),
    ("find", True),
    ("don't delete task 2", True),
    ("find my keys", False),
    ("call mom today", False),
    ("show my dad the photos", False),
    ("undo the changes", False),
    ("read CSS", False),
    ("", False),
])
def test_is_pure_command(text, expected):
    assert is_pure_command(text) is expected


# FALLBACKS AND INVALID INPUT

@pytest.mark.parametrize("message, expected", [
    ("asdf", "unknown"),
    ("purple banana clouds", "unknown_hint"),
    ("", "unknown"),
    ("   ", "unknown"),
    (None, "unknown"),
    (123, "unknown"),
])
def test_unknown_or_invalid_message(message, expected):
    result = parse_message(message)

    assert result["intent"] == expected
    assert result["task_title"] is None
    assert result["task_id"] is None
    assert result["due_date"] is None
    assert result["refers_back"] is False
    assert result["edit_field"] is None
