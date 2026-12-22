import sys
import os
import pytest
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from chatbot.chatbot_engine import parse_message,is_pure_command


@pytest.mark.parametrize("message, expected", [
    # specific intents must not be swallowed by broader ones
    ("how many tasks do I have", "count_tasks"),
    ("complete task number 3", "complete_task"),
    ("how do I add a task", "help"),
    ("what tasks do I have today", "tasks_today"),
    ("show tasks today", "tasks_today"),
    ("show overdue tasks", "show_overdue"),
    ("complete task 2 today", "complete_task"),
    ("task 2 is done", "complete_task"),
    ("hey show tasks", "show_tasks"),
    ("find dentist", "search_tasks"),
    # add verbs must win over the verbs inside the title
    ("remind me to find my keys", "add_task"),
    ("add delete old files", "add_task"),
    ("remind me to finish the report", "add_task"),
    ("remind me to undo the changes", "add_task"),
    # weak verbs only apply when nothing else matches
    ("I need to call the doctor", "add_task"),
    ("I need to finish the report", "add_task"),
    ("I want to see my tasks", "show_tasks"),
    ("I need to change the oil", "add_task"),
    # edit: needs an ID and the word "task", and beats complete
    ("rename task 2 to buy vegetables", "edit_task"),
    ("rename task 2 to finish report", "edit_task"),
    ("reschedule task 3 to tomorrow", "edit_task"),
    # undo
    ("undo", "undo"),
    ("undo delete task 2", "undo"),
    ("how do I undo", "help"),
    # deliberately not matched
    ("get milk", "unknown_hint"),
    ("I have a dentist appointment tomorrow", "unknown_hint"),
    ("move my meeting to 3pm", "unknown_hint"),
    ("change the report to 5 pages", "unknown_hint"),
    # references to the previous task
    ("complete it", "complete_task"),
    ("delete that", "delete_task"),
    ("mark it as done", "complete_task"),
    ("complete the last task", "complete_task"),
    ("delete the previous task", "delete_task"),
    ("rename it to buy bread", "edit_task"),
    ("reschedule that to friday", "edit_task"),
    ("reschedule it to tomorrow at 3pm", "edit_task"),
    # references must not hijack other intents
    ("I need to finish that report", "add_task"),
    ("remind me to call him about it", "add_task"),
    ("cancel that", "unknown_hint"),
    ("show tasks", True),
    ("how many tasks do I have", True),
    ("undo", True),
    ("complete task 2", True),
    ("find my keys", False),
    ("call mom today", False),
    ("show my dad the photos", False),
    ("undo the changes", False),
])
def test_intent_collisions(message, expected):
    assert parse_message(message)["intent"] == expected


# --- add ---

def test_add_task_basic():
    result = parse_message("add buy groceries")
    assert result["intent"] == "add_task"
    assert result["task_title"] is not None


def test_add_task_with_remind():
    result = parse_message("remind me to call mom")
    assert result["intent"] == "add_task"


def test_add_task_with_date():
    result = parse_message("add dentist appointment tomorrow")
    assert result["intent"] == "add_task"
    assert result["due_date"] is not None


def test_add_task_with_need():
    result = parse_message("I need to call the doctor")
    assert result["intent"] == "add_task"


def test_add_task_with_schedule():
    result = parse_message("schedule meeting tomorrow")
    assert result["intent"] == "add_task"


def test_title_is_clean():
    assert parse_message("I need to call the doctor")["task_title"] == "Call the doctor"


# --- show / help / greeting ---

def test_list_tasks():
    assert parse_message("list tasks")["intent"] == "show_tasks"


def test_help_intent():
    assert parse_message("help")["intent"] == "help"


def test_greeting_intent():
    assert parse_message("hello there")["intent"] == "greeting"


# --- complete / delete ---

def test_complete_task():
    result = parse_message("complete task 3")
    assert result["intent"] == "complete_task"
    assert result["task_id"] == 3


def test_finish_task():
    result = parse_message("I finished task 2")
    assert result["intent"] == "complete_task"
    assert result["task_id"] == 2


def test_delete_task():
    result = parse_message("delete task 4")
    assert result["intent"] == "delete_task"
    assert result["task_id"] == 4


def test_complete_task_without_id():
    result = parse_message("complete task")
    assert result["intent"] == "complete_task"
    assert result["task_id"] is None


def test_delete_task_without_id():
    result = parse_message("delete task")
    assert result["intent"] == "delete_task"
    assert result["task_id"] is None


def test_multi_digit_id():
    assert parse_message("delete task 12")["task_id"] == 12


def test_number_word_does_not_crash():
    result = parse_message("complete task one")
    assert result["intent"] == "complete_task"
    assert result["task_id"] is None


# --- search ---

def test_search_extracts_keyword():
    result = parse_message("find dentist")
    assert result["intent"] == "search_tasks"
    assert result["task_title"] == "dentist"


def test_search_without_keyword():
    result = parse_message("find")
    assert result["intent"] == "search_tasks"
    assert result["task_title"] is None


# --- edit ---

def test_edit_extracts_title():
    result = parse_message("rename task 2 to buy vegetables")
    assert result["task_id"] == 2
    assert result["task_title"] == "Buy vegetables"


def test_edit_extracts_date():
    result = parse_message("reschedule task 3 to tomorrow")
    assert result["task_id"] == 3
    assert result["due_date"] is not None
    assert result["task_title"] is None


def test_edit_without_new_value():
    result = parse_message("rename task 2")
    assert result["intent"] == "edit_task"
    assert result["task_id"] == 2
    assert result["task_title"] is None
    assert result["due_date"] is None


# --- unknown ---

def test_unknown_single_word():
    assert parse_message("asdf")["intent"] == "unknown"


def test_unknown_hint_for_phrases():
    assert parse_message("purple banana clouds")["intent"] == "unknown_hint"

def test_reference_sets_flag_without_id():
    result = parse_message("complete it")
    assert result["refers_back"] is True
    assert result["task_id"] is None


def test_explicit_id_is_not_a_reference():
    result = parse_message("complete task 3")
    assert result["refers_back"] is False
    assert result["task_id"] == 3


def test_last_week_is_not_a_reference():
    assert parse_message("delete tasks from last week")["refers_back"] is False


def test_time_after_to_is_not_a_task_id():
    result = parse_message("reschedule it to tomorrow at 3pm")
    assert result["task_id"] is None
    assert result["refers_back"] is True
    assert result["due_date"] is not None

def test_is_pure_command(text, expected):
    assert is_pure_command(text) is expected