import sys
import os
import pytest
import database
from app import app
from services.task_service import add_task, get_tasks
from routes.task_routes import LAST_TASK_TTL, PENDING_TTL
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "test.db"))
    database.init_db()
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


def say(client, message):
    return client.post("/api/chat", json={"message": message}).get_json()["response"]


def last_task(client):
    with client.session_transaction() as s:
        return s.get("last_task")



def test_empty_message(client):
    assert "Please type something" in say(client, "")


def test_add_and_show(client):
    assert "I added 'Buy milk'" in say(client, "add buy milk")
    assert "Buy milk" in say(client, "show tasks")


def test_add_with_date_shows_due(client):
    assert "Due:" in say(client, "add dentist appointment tomorrow")
    assert get_tasks()[0].due_date is not None


def test_count_tasks(client):
    say(client, "add buy milk")
    say(client, "add call mom")
    assert "<b>2</b>" in say(client, "how many tasks do I have")


def test_unknown_hint_response(client):
    assert "Did you want to add something" in say(client, "get milk")


def test_logging_records_intent(client):
    say(client, "show tasks")
    with database.get_connection() as conn:
        rows = conn.execute("SELECT user_input, detected_intent FROM logs").fetchall()
    assert rows[0]["user_input"] == "show tasks"
    assert rows[0]["detected_intent"] == "show_tasks"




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


def test_cancel_without_pending_is_not_special(client):
    assert "didn't quite understand" in say(client, "cancel")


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
    assert task.due_date is not None


def test_search_asks_for_keyword(client):
    say(client, "add book dentist")
    assert "search for" in say(client, "find")
    assert "dentist" in say(client, "dentist").lower()


def test_search_no_results(client):
    say(client, "add buy milk")
    assert "No pending tasks match" in say(client, "find zebra")




def test_complete_nonexistent_task(client):
    assert "couldn't find" in say(client, "complete task 99")


def test_edit_nonexistent_task(client):
    assert "couldn't find" in say(client, "rename task 99 to something")


def test_edit_without_new_value_prompts(client):
    say(client, "add buy milk")
    assert "What should I change it to" in say(client, "rename task 1")


def test_edit_changes_title(client):
    say(client, "add buy milk")
    assert "updated" in say(client, "rename task 1 to buy vegetables")
    assert get_tasks()[0].title == "Buy vegetables"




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


def test_undo_history_is_capped_at_ten(client):
    for _ in range(12):
        say(client, "add buy milk")
    for _ in range(10):
        say(client, "undo")
    assert "nothing to undo" in say(client, "undo")
    assert len(get_tasks()) == 2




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
    assert get_tasks()[0].due_date is not None


def test_reference_without_context(client):
    assert "not sure which task" in say(client, "complete it")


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


def test_title_containing_date_word_is_a_title(client):
    say(client, "add")
    assert "I added 'Call mom today'" in say(client, "call mom today")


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




def age(client, key, seconds):
    """Make a stored context look `seconds` older."""
    with client.session_transaction() as s:
        s[key] = {**s[key], "at": s[key]["at"] - seconds}  




def test_last_task_expires(client):
    say(client, "add buy milk")
    age(client, "last_task", LAST_TASK_TTL + 1)
    assert "not sure which task" in say(client, "complete it")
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
    assert "didn't quite understand" in say(client, "1")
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


def test_cancel_after_expiry_is_not_special(client):
    say(client, "add buy milk")
    say(client, "complete task")
    age(client, "pending", PENDING_TTL + 1)
    assert "didn't quite understand" in say(client, "cancel")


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