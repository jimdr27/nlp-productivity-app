import re
import time
from dataclasses import asdict
from datetime import datetime

from flask import Blueprint, jsonify, request, session

from services.task_service import (
    add_task, get_tasks, complete_task, delete_task, log_interaction,
    search_tasks, update_task, get_task, restore_task,
)
from chatbot.chatbot_engine import (
    parse_message,
    is_pure_command,
    extract_task_details,
    parse_due_date,
    REF_PATTERN,
)

task_bp = Blueprint("tasks", __name__)

MAX_UNDO = 5
MAX_ATTEMPTS = 2
LAST_TASK_TTL = 10 * 60
PENDING_TTL = 5 * 60
MAX_TASK_ID = 2**63 - 1

CANCEL_WORDS = {
    "cancel", "nevermind", "never mind", "stop",
    "cancel it", "cancel that", "cancel this",
    "cancel this operation", "forget it", "stop it",
}
READ_ONLY = {
    "show_tasks", "tasks_today", "show_overdue",
    "count_tasks", "help", "greeting",
}
FREE_TEXT_SLOTS = {"title", "keyword", "new_title", "new_due_date"}
TARGETED = {"complete_task", "delete_task", "edit_task"}

NO_CONTEXT_MSG = (
    "I'm not sure which task you mean. "
    "Tell me its number, for example <b>complete task 2</b>."
)


# ============================================================
# FORMATTING AND VALIDATION
# ============================================================

def format_due_date(due):
    if not due:
        return None

    try:
        return datetime.strptime(
            due, "%Y-%m-%d %H:%M"
        ).strftime("%d %b at %H:%M")
    except ValueError:
        return due


def valid_task_id(task_id):
    return type(task_id) is int and 0 < task_id <= MAX_TASK_ID


def explicit_mutation_target(message, task_id, intent):
    """Reject ambiguous numeric targets for completion/deletion.

    Accept an explicit 'task 2' or an unambiguous short command such
    as 'delete 2'. An arbitrary number in 'delete 2 emails' is not
    sufficient evidence that the user means a database task ID.
    """
    for match in re.finditer(r"\btask\s+#?([0-9]{1,19})\b", message, re.I):
        if int(match.group(1)) == task_id:
            return True

    verbs = (
        r"complete|finish|finished|done|mark|close|check"
        if intent == "complete_task"
        else r"delete|remove|cancel|drop|erase"
    )
    match = re.fullmatch(
        r"\s*(?:(?:please|can you|could you|would you)\s+)*"
        r"(?:(?:i\s+)?(?:want|need)\s+to\s+)?"
        r"(?:" + verbs + r")\s+#?([0-9]{1,19})"
        r"(?:\s+(?:as\s+done|done|please|now))*[.!?]*\s*",
        message,
        re.I,
    )
    return bool(match and int(match.group(1)) == task_id)


# ============================================================
# CONVERSATIONAL CONTEXT
# ============================================================

def remember_task(task_id, title):
    session["last_task"] = {
        "id": task_id, "title": title, "at": time.time(),
    }


def forget_task(task_id):
    last = session.get("last_task")
    if last and last["id"] == task_id:
        session.pop("last_task", None)


def remember_if_single(tasks):
    """Keep a reference only when a query returns exactly one task."""
    if len(tasks) == 1:
        remember_task(tasks[0].id, tasks[0].title)
    else:
        session.pop("last_task", None)


def get_last_task():
    last = session.get("last_task")
    if not last:
        return None

    if time.time() - last.get("at", 0) > LAST_TASK_TTL:
        session.pop("last_task", None)
        return None

    task_id = last.get("id")
    task = get_task(task_id) if valid_task_id(task_id) else None

    if not task or task.status != "pending":
        session.pop("last_task", None)
        return None

    return last


def get_pending():
    """Return (pending_action, expired)."""
    pending = session.get("pending")

    if pending and time.time() - pending.get("at", 0) > PENDING_TTL:
        session.pop("pending", None)
        return None, True

    return pending, False


def set_pending(intent, slot, **data):
    session["pending"] = {
        "intent": intent,
        "slot": slot,
        "data": data,
        "attempts": 0,
        "at": time.time(),
    }


def clear_pending():
    session.pop("pending", None)


def touch_pending(pending):
    pending["at"] = time.time()
    session["pending"] = pending


def is_cancel(message):
    return message.strip().lower().rstrip(".!?").strip() in CANCEL_WORDS


def extract_pending_task_id(message):
    """Accept only a standalone ID or an explicit contextual reference."""
    text = message.strip().rstrip(".!?").strip()

    match = re.fullmatch(
        r"(?:task\s+)?#?([0-9]{1,19})",
        text,
        re.I,
    )

    if match:
        task_id = int(match.group(1))
        return task_id if valid_task_id(task_id) else None

    if REF_PATTERN.fullmatch(text):
        last = get_last_task()
        return last["id"] if last else None

    return None


def classify_while_pending(pending, parsed, message):
    """Classify a message as an answer, side question or new command."""
    intent = parsed["intent"]
    slot = pending["slot"]
    text = message.strip().rstrip(".!?").strip()

    # Explicit ID/reference answers take priority over NLP keywords.
    if slot == "task_id" and (
        re.fullmatch(r"(?:task\s+)?#?[0-9]+", text, re.I)
        or REF_PATTERN.fullmatch(text)
    ):
        return "answer"

    # A standalone "today" can supply a missing date.
    if slot in {"title", "new_due_date"} and text.lower() == "today":
        return "answer"

    if intent in {"unknown", "unknown_hint"}:
        return "answer"

    # "undo" is an explicit new command, not a title or a date.
    if intent == "undo" and is_pure_command(message):
        return "command"

    if slot in FREE_TEXT_SLOTS and intent != "add_task":
        targeted = intent in TARGETED and (
            parsed["task_id"] is not None or parsed["refers_back"]
        )
        new_search = (
            slot == "keyword"
            and intent == "search_tasks"
            and bool(parsed["task_title"])
        )

        if not (targeted or new_search or is_pure_command(message)):
            return "answer"

    if intent == "search_tasks":
        if parsed["task_title"] and slot == "task_id":
            return "side"
        return "command"

    return "side" if intent in READ_ONLY else "command"


def reminder_for(pending):
    slot = pending["slot"]
    reminders = {
        "title": "Still waiting: what should I add?",
        "new_title": "Still waiting for the new task title.",
        "new_due_date": "Still waiting for the new deadline.",
        "keyword": "Still waiting for a search keyword.",
    }

    if slot == "task_id":
        verbs = {
            "complete_task": "complete",
            "delete_task": "delete",
            "edit_task": "edit",
        }
        verb = verbs.get(pending["intent"], "modify")
        reminder = f"Still need a task number to {verb}."
    else:
        reminder = reminders.get(slot, "Still waiting for your answer.")

    return reminder + " (or say <b>cancel</b>)"


def prepend_message(response, notice):
    payload = response.get_json()
    payload["response"] = notice + "<br><br>" + payload["response"]
    return jsonify(payload), response.status_code


def with_reminder(response, pending):
    payload = response.get_json()
    payload["response"] += "<br><br>" + reminder_for(pending)
    return jsonify(payload), response.status_code


def retry_pending(pending, message):
    pending["attempts"] += 1

    if pending["attempts"] >= MAX_ATTEMPTS:
        clear_pending()
        return jsonify({
            "response": "I'll drop that for now. What else can I help with?"
        })

    touch_pending(pending)
    return jsonify({
        "response": message + " (Say <b>cancel</b> to stop.)"
    })


# ============================================================
# UNDO AND TASK HANDLERS
# ============================================================

def push_undo(entry):
    stack = session.get("undo_stack", [])
    stack.append(entry)
    session["undo_stack"] = stack[-MAX_UNDO:]


def snapshot(task_id):
    if not valid_task_id(task_id):
        return None

    task = get_task(task_id)
    return asdict(task) if task else None


def do_add(title, due=None):
    if not title or not title.strip():
        set_pending("add_task", "title", due=due)
        return jsonify({"response": "What should I add?"})

    new_id = add_task(title, due)

    push_undo({
        "type": "remove",
        "id": new_id,
        "label": f"adding '{title}'",
    })
    remember_task(new_id, title)
    clear_pending()

    date_msg = f" Due: {format_due_date(due)}." if due else ""
    return jsonify({
        "response": f"Got it! I added '{title}'.{date_msg}"
    })


def do_complete(task_id):
    snap = snapshot(task_id)

    if not snap or snap["status"] != "pending" or not complete_task(task_id):
        return jsonify({
            "response": f"I couldn't find a pending task with ID {task_id}."
        })

    push_undo({
        "type": "restore",
        "task": snap,
        "label": f"completing '{snap['title']}'",
    })
    forget_task(task_id)
    return jsonify({
        "response": f"Task {task_id} ('{snap['title']}') completed!"
    })


def do_delete(task_id):
    snap = snapshot(task_id)

    if not snap or snap["status"] != "pending" or not delete_task(task_id):
        return jsonify({
            "response": f"I couldn't find a pending task with ID {task_id}."
        })

    push_undo({
        "type": "restore",
        "task": snap,
        "label": f"deleting '{snap['title']}'",
    })
    forget_task(task_id)
    return jsonify({
        "response": f"Task {task_id} ('{snap['title']}') deleted."
    })


def handle_edit(task_id=None, title=None, due=None, edit_field=None):
    """Handle a complete edit request or ask for missing information."""
    if task_id is None:
        set_pending(
            "edit_task", "task_id",
            title=title, due=due, edit_field=edit_field,
        )
        return jsonify({
            "response": "Which task ID would you like to edit?"
        })

    snap = snapshot(task_id)

    if not snap or snap["status"] != "pending":
        return jsonify({
            "response": f"I couldn't find a pending task with ID {task_id}."
        })

    if title is None and due is None:
        if edit_field == "due_date":
            set_pending("edit_task", "new_due_date", task_id=task_id)
            return jsonify({
                "response": f"What should the new deadline of task {task_id} be?"
            })

        set_pending("edit_task", "new_title", task_id=task_id)
        return jsonify({
            "response": f"What should the new title of task {task_id} be?"
        })

    if not update_task(task_id, title=title, due_date=due):
        return jsonify({
            "response": f"I couldn't update task {task_id}."
        })

    changes = []
    if title is not None:
        changes.append(f"title is now '{title}'")
    if due is not None:
        changes.append(f"due {format_due_date(due)}")

    push_undo({
        "type": "restore",
        "task": snap,
        "label": f"editing '{snap['title']}'",
    })
    remember_task(task_id, title if title is not None else snap["title"])
    clear_pending()

    return jsonify({
        "response": f"Task {task_id} updated: {', '.join(changes)}."
    })


def task_lines(tasks):
    """Format task listings consistently in all chat queries."""
    lines = []
    for task in tasks:
        line = f"• [ID: {task.id}] {task.title}"
        formatted = format_due_date(task.due_date)
        if formatted:
            line += f" (Due: {formatted})"
        lines.append(line)
    return "<br>".join(lines)


def do_search(query):
    results = search_tasks(query)
    remember_if_single(results)

    if not results:
        return jsonify({"response": f"No pending tasks match '{query}'."})

    return jsonify({
        "response": (
            f"Found {len(results)} task(s) matching '{query}':<br>"
            + task_lines(results)
        )
    })


def do_undo():
    stack = session.get("undo_stack", [])

    if not stack:
        return jsonify({"response": "There's nothing to undo."})

    entry = stack[-1]

    if entry["type"] == "remove":
        if not delete_task(entry["id"]):
            # Discard an undo entry that can no longer be applied.
            stack.pop()
            session["undo_stack"] = stack
            return jsonify({
                "response": (
                    "That task no longer exists or is not pending, "
                    "so this change cannot be undone."
                )
            })
        forget_task(entry["id"])

    elif entry["type"] == "restore":
        restore_task(entry["task"])
        if entry["task"]["status"] == "pending":
            remember_task(entry["task"]["id"], entry["task"]["title"])
        else:
            forget_task(entry["task"]["id"])

    else:
        stack.pop()
        session["undo_stack"] = stack
        return jsonify({"response": "That undo operation is not supported."})

    # Remove the entry only after a successful operation.
    stack.pop()
    session["undo_stack"] = stack
    return jsonify({"response": f"Undid {entry['label']}."})


ID_ACTIONS = {
    "complete_task": do_complete,
    "delete_task": do_delete,
}


# ============================================================
# PENDING ACTION RESOLUTION
# ============================================================

def resolve_pending(pending, message):
    """Fill the missing information in an unfinished operation."""
    intent = pending["intent"]
    slot = pending["slot"]

    # Waiting for the title of a new task.
    if slot == "title":
        title, extracted_due = extract_task_details(
            message, strip_command=False,
        )
        due = extracted_due or pending["data"].get("due")

        if not title:
            if extracted_due:
                pending["data"]["due"] = extracted_due
                pending["attempts"] = 0
                touch_pending(pending)
                return jsonify({
                    "response": (
                        f"Due date set to {format_due_date(due)}. "
                        "What should I add?"
                    )
                })

            return retry_pending(pending, "Please provide a task title.")

        return do_add(title, due)

    # Waiting for the ID of an existing task.
    if slot == "task_id":
        task_id = extract_pending_task_id(message)

        if task_id is None:
            return retry_pending(
                pending, "I need a task number, for example <b>2</b>."
            )

        task = get_task(task_id)
        if not task or task.status != "pending":
            return retry_pending(
                pending,
                f"I couldn't find a pending task with ID {task_id}. "
                "Please provide another task number.",
            )

        if intent == "edit_task":
            saved = pending["data"]
            clear_pending()
            return handle_edit(
                task_id=task_id,
                title=saved.get("title"),
                due=saved.get("due"),
                edit_field=saved.get("edit_field"),
            )

        action = ID_ACTIONS.get(intent)
        clear_pending()

        if action is None:
            return jsonify({
                "response": "That operation is no longer available."
            })
        return action(task_id)

    # Waiting for a new title: preserve the user's capitalization.
    if slot == "new_title":
        title = message.strip()
        if not title:
            return retry_pending(pending, "Please provide a new title.")

        task_id = pending["data"].get("task_id")
        clear_pending()
        return handle_edit(
            task_id=task_id, title=title, edit_field="title",
        )

    # Waiting for a new deadline.
    if slot == "new_due_date":
        due = parse_due_date(message)

        if not due:
            return retry_pending(
                pending,
                "I couldn't understand that date. "
                "Try <b>tomorrow at 5 PM</b> or <b>Friday</b>.",
            )

        task_id = pending["data"].get("task_id")
        clear_pending()
        return handle_edit(
            task_id=task_id, due=due, edit_field="due_date",
        )

    # Waiting for a search keyword.
    if slot == "keyword":
        query = message.strip()
        if not query:
            return retry_pending(pending, "Please provide a search keyword.")

        clear_pending()
        return do_search(query)

    clear_pending()
    return jsonify({
        "response": "Something went wrong with that request. Please try again."
    })


# ============================================================
# INTENT DISPATCH
# ============================================================

def dispatch(parsed, message):
    """Run one parsed command and return a Flask JSON response."""
    intent = parsed["intent"]

    if intent == "add_task":
        return do_add(parsed["task_title"], parsed["due_date"])

    elif intent in ID_ACTIONS:
        task_id = parsed["task_id"]
        verb = "complete" if intent == "complete_task" else "delete"

        if task_id is None:
            set_pending(intent, "task_id")
            return jsonify({
                "response": f"Which task ID would you like to {verb}? (e.g., <b>2</b>)"
            })

        if not valid_task_id(task_id):
            return jsonify({"response": "Please provide a valid task number."})

        # A resolved pronoun is already backed by conversation context.
        # Otherwise require an explicit ID, not just any number in the text.
        if not parsed["refers_back"] and not explicit_mutation_target(
            message, task_id, intent
        ):
            set_pending(intent, "task_id")
            return jsonify({
                "response": f"Which task number do you mean? Please specify the ID to {verb}."
            })

        return ID_ACTIONS[intent](task_id)

    elif intent == "edit_task":
        return handle_edit(
            task_id=parsed["task_id"],
            title=parsed["task_title"],
            due=parsed["due_date"],
            edit_field=parsed.get("edit_field"),
        )

    elif intent == "greeting":
        return jsonify({
            "response": (
                "Hello! I'm your task assistant. You can try:<br>"
                "• add buy groceries<br>"
                "• show tasks<br>"
                "• complete task 1<br>"
                "• delete task 2<br>"
                "• show tasks today"
            )
        })

    elif intent == "tasks_today":
        today = datetime.now().strftime("%Y-%m-%d")
        tasks = [
            task for task in get_tasks()
            if task.due_date and task.due_date.startswith(today)
        ]
        remember_if_single(tasks)

        if not tasks:
            return jsonify({"response": "No tasks due today 🎉"})

        return jsonify({
            "response": "Today's tasks:<br>" + task_lines(tasks)
        })

    elif intent == "show_tasks":
        tasks = get_tasks()
        remember_if_single(tasks)

        if not tasks:
            return jsonify({"response": "You have no pending tasks! 🎉"})

        return jsonify({
            "response": "Here are your tasks:<br>" + task_lines(tasks),
            "tasks": [
                {"id": task.id, "title": task.title}
                for task in tasks
            ],
        })

    elif intent == "help":
        return jsonify({
            "response": (
                "Here's what I understand:<br><br>"
                "• <b>add</b> [task] — add a new task<br>"
                "• <b>add</b> [task] <b>on/by</b> [date] — add with due date<br>"
                "• <b>show tasks</b> — list all pending tasks<br>"
                "• <b>show tasks today</b> — list tasks due today<br>"
                "• <b>show overdue tasks</b> — list overdue tasks<br>"
                "• <b>complete task</b> [id] — mark a task as done<br>"
                "• <b>delete task</b> [id] — remove a task<br>"
                "• <b>how many tasks</b> — count pending tasks<br>"
                "• <b>find</b> [keyword] — search your tasks<br>"
                "• <b>rename task</b> [id] <b>to</b> [new title]<br>"
                "• <b>reschedule task</b> [id] <b>to</b> [date]<br>"
                "• <b>undo</b> — reverse your last change<br>"
                "• <b>cancel</b> — cancel an unfinished request<br>"
                "• <b>complete it</b>, <b>delete that</b>, "
                "<b>rename it to</b> [title] — refer to the last task<br><br>"
                "You can also use the task panel to complete or delete tasks."
            )
        })

    elif intent == "count_tasks":
        count = len(get_tasks())

        if count == 0:
            return jsonify({
                "response": "You have no pending tasks! Great job."
            })

        if count == 1:
            return jsonify({
                "response": "You have <b>1</b> pending task."
            })

        return jsonify({
            "response": f"You have <b>{count}</b> pending tasks."
        })

    elif intent == "search_tasks":
        query = parsed["task_title"]

        if not query:
            set_pending("search_tasks", "keyword")
            return jsonify({
                "response": "What would you like me to search for?"
            })

        return do_search(query)

    elif intent == "show_overdue":
        now = datetime.now().strftime("%Y-%m-%d %H:%M")
        overdue = [
            task for task in get_tasks()
            if task.due_date and task.due_date < now
        ]
        remember_if_single(overdue)

        if not overdue:
            return jsonify({"response": "Nothing is overdue 🎉"})

        return jsonify({
            "response": "Overdue tasks:<br>" + task_lines(overdue)
        })

    elif intent == "undo":
        return do_undo()

    elif intent == "unknown_hint":
        return jsonify({
            "response": (
                "Did you want to add something? Try:<br>"
                f"• <b>add</b> {message}<br><br>"
                "Or type <b>show tasks</b> to see your list."
            )
        })

    return jsonify({
        "response": (
            "I didn't quite understand that.<br><br>"
            "Here's what I can do:<br>"
            "• <b>add</b> buy groceries<br>"
            "• <b>show</b> tasks<br>"
            "• <b>complete</b> task 1<br>"
            "• <b>delete</b> task 3<br>"
            "• <b>show</b> tasks today<br>"
            "Or type <b>help</b> for all supported commands."
        )
    })


# ============================================================
# API ENDPOINTS
# ============================================================

@task_bp.route("/tasks", methods=["GET"])
def get_all_tasks():
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    return jsonify([
        {
            "id": task.id,
            "title": task.title,
            "due_date": task.due_date,
            "status": task.status,
            "overdue": bool(task.due_date and task.due_date < now),
        }
        for task in get_tasks()
    ])


@task_bp.route("/test-nlp", methods=["POST"])
def test_nlp():
    data = request.get_json(silent=True)

    if not isinstance(data, dict):
        return jsonify({"error": "Invalid request"}), 400

    message = data.get("message")

    if not isinstance(message, str) or not message.strip():
        return jsonify({"error": "No message provided"}), 400

    parsed = parse_message(message.strip())
    return jsonify({"original": message, "parsed": parsed})


@task_bp.route("/reset", methods=["POST"])
def reset_context():
    clear_pending()
    session.pop("last_task", None)
    # Keep undo history: clearing chat does not reverse task changes.
    return jsonify({"ok": True})


@task_bp.route("/chat", methods=["POST"])
def chat():
    data = request.get_json(silent=True)

    if not isinstance(data, dict):
        return jsonify({"response": "Invalid request."}), 400

    message = data.get("message")

    if not isinstance(message, str) or not message.strip():
        return jsonify({"response": "Please type something!"}), 400

    message = message.strip()
    pending, expired = get_pending()

    # Cancellation can be handled without running NLP.
    if is_cancel(message):
        if pending:
            clear_pending()
            log_interaction(message, "cancel_pending")
            return jsonify({
                "response": "Okay, cancelled. What else can I help with?"
            })

        log_interaction(message, "cancel_no_pending")
        return jsonify({
            "response": (
                "The previous question timed out."
                if expired
                else "There is no unfinished operation to cancel."
            )
        })

    # Parse each message exactly once.
    parsed = parse_message(message)

    if pending:
        kind = classify_while_pending(pending, parsed, message)

        if kind == "answer":
            log_interaction(message, f"{pending['intent']}_slot_fill")
            return resolve_pending(pending, message)

        if kind == "side":
            touch_pending(pending)
            log_interaction(message, f"{parsed['intent']}_side_question")
            return with_reminder(dispatch(parsed, message), pending)

        # A new command replaces the pending action.
        clear_pending()

    log_interaction(message, parsed["intent"])

    # Resolve references to the last task.
    if parsed["refers_back"] and parsed["task_id"] is None:
        last = get_last_task()

        if not last:
            response = jsonify({"response": NO_CONTEXT_MSG})
            if expired:
                return prepend_message(response, "The previous question timed out.")
            return response

        parsed["task_id"] = last["id"]

    response = dispatch(parsed, message)

    if expired:
        return prepend_message(response, "The previous question timed out.")

    return response
