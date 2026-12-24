import re
import sqlite3
import time
import json
from dataclasses import asdict
from datetime import datetime

from flask import Blueprint, current_app, jsonify, request, session

from services.task_service import (
    add_task, get_tasks, complete_task, delete_task, log_interaction,
    search_tasks, update_task, get_task, restore_task,
)
from chatbot.chatbot_engine import (
    parse_message,
    extract_task_id,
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
MAX_MESSAGE_LENGTH = 500
MAX_SESSION_VALUE_BYTES = 3500

PENDING_ID_RE = re.compile(
    r"(?:task\s+(?:number\s+)?)?#?([0-9]{1,19})(?:\s+please)?",
    re.IGNORECASE,
)

GUI_ACTION_RE = re.compile(
    r"(complete|delete)\s+task\s+([0-9]{1,19})",
    re.IGNORECASE,
)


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




def format_due_date(due):
    if not due:
        return None

    try:
        return datetime.strptime(
            due, "%Y-%m-%d %H:%M"
        ).strftime("%d %b at %H:%M")
    except ValueError:
        return due

def serialize_task(task, now=None):
    if now is None:
        now = datetime.now().strftime("%Y-%m-%d %H:%M")

    return {
        "id": task.id,
        "title": task.title,
        "due_date": task.due_date,
        "status": task.status,
        "overdue": bool(
            task.status == "pending"
            and task.due_date
            and task.due_date < now
        ),
    }



def valid_task_id(task_id):
    return type(task_id) is int and 0 < task_id <= MAX_TASK_ID


def explicit_mutation_target(message, task_id, intent):
    

    return (
        intent in TARGETED
        and valid_task_id(task_id)
        and extract_task_id(message) == task_id
    )




def remember_task(task_id, title):
    session["last_task"] = {
        "id": task_id, "title": title, "at": time.time(),
    }


def forget_task(task_id):
    last = session.get("last_task")
    if last and last["id"] == task_id:
        session.pop("last_task", None)


def remember_if_single(tasks):
    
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
    

    text = message.strip().rstrip(".!?").strip()

    match = PENDING_ID_RE.fullmatch(text)

    if match:
        task_id = int(match.group(1))

        if valid_task_id(task_id):
            return task_id

        return None

    if REF_PATTERN.fullmatch(text):
        last = get_last_task()

        return last["id"] if last else None

    return None


def classify_while_pending(pending, parsed, message):
    

    intent = parsed["intent"]
    slot = pending["slot"]

    text = message.strip().rstrip(".!?").strip()

    
    if slot == "task_id" and (
        PENDING_ID_RE.fullmatch(text)
        or REF_PATTERN.fullmatch(text)
    ):
        return "answer"

    
    if slot in FREE_TEXT_SLOTS and text.lower() == "today":
        return "answer"

    
    if intent in {"unknown", "unknown_hint"}:
        return "answer"

    
    if intent in TARGETED:
        return "command"

    
    if intent == "undo" and is_pure_command(message):
        return "command"

    
    if slot in FREE_TEXT_SLOTS and intent != "add_task":

        new_search = (
            slot == "keyword"
            and intent == "search_tasks"
            and bool(parsed["task_title"])
        )

        if not (new_search or is_pure_command(message)):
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


def reply(outcome, payload, status=200):
    
    response = jsonify({**payload, "outcome": outcome})
    response.status_code = status
    return response


def replace_payload(response, payload):
    
    updated = jsonify(payload)
    updated.status_code = response.status_code
    return updated


def with_reminder(response, pending):
    payload = response.get_json()
    payload["response"] += "<br><br>" + reminder_for(pending)
    return replace_payload(response, payload)


def retry_pending(pending, message, outcome="invalid_input"):
    pending["attempts"] += 1

    if pending["attempts"] >= MAX_ATTEMPTS:
        clear_pending()
        return reply(outcome, {
            "response": "I'll drop that for now. What else can I help with?"
        })

    touch_pending(pending)
    return reply(outcome, {
        "response": message + " (Say <b>cancel</b> to stop.)"
    })




def push_undo(entry):
    stack = session.get("undo_stack", [])
    stack.append(entry)
    session["undo_stack"] = stack[-MAX_UNDO:]

def trim_undo_history():
    

    stack = list(session.get("undo_stack", []))

    if not stack:
        return False

    serializer = (
        current_app.session_interface.get_signing_serializer(
            current_app
        )
    )

    if serializer is None:
        return False

    original_length = len(stack)

    while stack:
        candidate = dict(session)
        candidate["undo_stack"] = stack

        value = serializer.dumps(candidate)

        if len(value.encode("utf-8")) <= MAX_SESSION_VALUE_BYTES:
            break

        
        stack.pop(0)

    if len(stack) == original_length:
        return False

    session["undo_stack"] = stack

    return True

def snapshot(task_id):
    if not valid_task_id(task_id):
        return None

    task = get_task(task_id)
    return asdict(task) if task else None


def do_add(title, due=None):
    if not title or not title.strip():
        set_pending("add_task", "title", due=due)
        return reply("slot_prompt", {"response": "What should I add?"})

    new_id = add_task(title, due)

    push_undo({
        "type": "remove",
        "id": new_id,
        "label": f"adding '{title}'",
    })
    remember_task(new_id, title)
    clear_pending()

    date_msg = f" Due: {format_due_date(due)}." if due else ""
    return reply("success", {
        "response": f"Got it! I added '{title}'.{date_msg}"
    })


def do_complete(task_id):
    snap = snapshot(task_id)

    if not snap or snap["status"] != "pending" or not complete_task(task_id):
        return reply("not_found", {
            "response": f"I couldn't find a pending task with ID {task_id}."
        })

    push_undo({
        "type": "restore",
        "task": snap,
        "label": f"completing '{snap['title']}'",
    })
    forget_task(task_id)
    return reply("success", {
        "response": f"Task {task_id} ('{snap['title']}') completed!"
    })


def do_delete(task_id):
    snap = snapshot(task_id)

    if not snap or snap["status"] != "pending" or not delete_task(task_id):
        return reply("not_found", {
            "response": f"I couldn't find a pending task with ID {task_id}."
        })

    push_undo({
        "type": "restore",
        "task": snap,
        "label": f"deleting '{snap['title']}'",
    })
    forget_task(task_id)
    return reply("success", {
        "response": f"Task {task_id} ('{snap['title']}') deleted."
    })


def handle_edit(task_id=None, title=None, due=None, edit_field=None):
    
    if task_id is None:
        set_pending(
            "edit_task", "task_id",
            title=title, due=due, edit_field=edit_field,
        )
        return reply("slot_prompt", {
            "response": "Which task ID would you like to edit?"
        })

    snap = snapshot(task_id)

    if not snap or snap["status"] != "pending":
        return reply("not_found", {
            "response": f"I couldn't find a pending task with ID {task_id}."
        })

    if title is None and due is None:
        if edit_field == "due_date":
            set_pending("edit_task", "new_due_date", task_id=task_id)
            return reply("slot_prompt", {
                "response": f"What should the new deadline of task {task_id} be?"
            })

        set_pending("edit_task", "new_title", task_id=task_id)
        return reply("slot_prompt", {
            "response": f"What should the new title of task {task_id} be?"
        })

    
    if title is not None and title == snap["title"]:
        title = None

    if due is not None and due == snap["due_date"]:
        due = None

    
    if title is None and due is None:
        clear_pending()
        remember_task(task_id, snap["title"])

        return reply("no_change", {
            "response": "The task already has those details."
        })

    if not update_task(task_id, title=title, due_date=due):
        return reply("no_change", {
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

    return reply("success", {
        "response": f"Task {task_id} updated: {', '.join(changes)}."
    })


def task_lines(tasks):
    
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
        return reply("success", {"response": f"No pending tasks match '{query}'."})

    return reply("success", {
        "response": (
            f"Found {len(results)} task(s) matching '{query}':<br>"
            + task_lines(results)
        )
    })


def do_undo():
    stack = session.get("undo_stack", [])

    if not stack:
        return reply("no_change", {"response": "There's nothing to undo."})

    entry = stack[-1]

    if entry["type"] == "remove":
        if not delete_task(entry["id"]):
            
            stack.pop()
            session["undo_stack"] = stack
            return reply("no_change", {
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
        return reply("error", {"response": "That undo operation is not supported."})

    
    stack.pop()
    session["undo_stack"] = stack
    return reply("success", {"response": f"Undid {entry['label']}."})


ID_ACTIONS = {
    "complete_task": do_complete,
    "delete_task": do_delete,
}




def resolve_pending(pending, message):
    
    intent = pending["intent"]
    slot = pending["slot"]

    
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
                return reply("slot_prompt", {
                    "response": (
                        f"Due date set to {format_due_date(due)}. "
                        "What should I add?"
                    )
                })

            return retry_pending(pending, "Please provide a task title.")

        return do_add(title, due)

    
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
                outcome="not_found",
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
            return reply("error", {
                "response": "That operation is no longer available."
            })
        return action(task_id)

    
    if slot == "new_title":
        title = message.strip()
        if not title:
            return retry_pending(pending, "Please provide a new title.")

        task_id = pending["data"].get("task_id")
        clear_pending()
        return handle_edit(
            task_id=task_id, title=title, edit_field="title",
        )

    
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

    
    if slot == "keyword":
        query = message.strip()
        if not query:
            return retry_pending(pending, "Please provide a search keyword.")

        clear_pending()
        return do_search(query)

    clear_pending()
    return reply("error", {
        "response": "Something went wrong with that request. Please try again."
    })




def dispatch(parsed, message):
    
    intent = parsed["intent"]

    if intent == "add_task":
        return do_add(parsed["task_title"], parsed["due_date"])

    elif intent in ID_ACTIONS:
        task_id = parsed["task_id"]
        verb = "complete" if intent == "complete_task" else "delete"

        if task_id is None:
            set_pending(intent, "task_id")
            return reply("slot_prompt", {
                "response": f"Which task ID would you like to {verb}? (e.g., <b>2</b>)"
            })

        if not valid_task_id(task_id):
            return reply("invalid_input", {"response": "Please provide a valid task number."})

        
        if not parsed["refers_back"] and not explicit_mutation_target(
            message, task_id, intent
        ):
            set_pending(intent, "task_id")
            return reply("slot_prompt", {
                "response": f"Which task number do you mean? Please specify the ID to {verb}."
            })

        return ID_ACTIONS[intent](task_id)

    elif intent == "edit_task":
        task_id = parsed["task_id"]

        if task_id is not None and not valid_task_id(task_id):
            return reply("invalid_input", {
                "response": "Please provide a valid task number."
            })

        if task_id is not None and not parsed["refers_back"]:

            if not explicit_mutation_target(
                message,
                task_id,
                intent,
            ):
                task_id = None

        return handle_edit(
            task_id=task_id,
            title=parsed["task_title"],
            due=parsed["due_date"],
            edit_field=parsed.get("edit_field"),
        )

    elif intent == "greeting":
        return reply("success", {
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
            return reply("success", {"response": "No tasks due today 🎉"})

        return reply("success", {
            "response": "Today's tasks:<br>" + task_lines(tasks)
        })

    elif intent == "show_tasks":
        tasks = get_tasks()

        remember_if_single(tasks)

        if not tasks:
            return reply("success", {
                "response": "You have no pending tasks! 🎉",
                "tasks": [],
            })

        now = datetime.now().strftime("%Y-%m-%d %H:%M")

        return reply("success", {
            "response": "Here are your tasks:<br>" + task_lines(tasks),
            "tasks": [
                serialize_task(task, now)
                for task in tasks
            ],
        })

    elif intent == "help":
        return reply("success", {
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
            return reply("success", {
                "response": "You have no pending tasks! Great job."
            })

        if count == 1:
            return reply("success", {
                "response": "You have <b>1</b> pending task."
            })

        return reply("success", {
            "response": f"You have <b>{count}</b> pending tasks."
        })

    elif intent == "search_tasks":
        query = parsed["task_title"]

        if not query:
            set_pending("search_tasks", "keyword")
            return reply("slot_prompt", {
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
            return reply("success", {"response": "Nothing is overdue 🎉"})

        return reply("success", {
            "response": "Overdue tasks:<br>" + task_lines(overdue)
        })

    elif intent == "undo":
        return do_undo()

    elif intent == "unknown_hint":
        return reply("fallback", {
            "response": (
                "Did you want to add something? Try:<br>"
                f"• <b>add</b> {message}<br><br>"
                "Or type <b>show tasks</b> to see your list."
            )
        })

    return reply("fallback", {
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




@task_bp.route("/tasks", methods=["GET"])
def get_all_tasks():
    now = datetime.now().strftime("%Y-%m-%d %H:%M")

    return jsonify([
        serialize_task(task, now)
        for task in get_tasks()
    ])


@task_bp.route("/test-nlp", methods=["POST"])
def test_nlp():
    data = request.get_json(silent=True)

    if not isinstance(data, dict):
        return jsonify({
            "error": "Invalid request"
        }), 400

    message = data.get("message")

    if not isinstance(message, str) or not message.strip():
        return jsonify({
            "error": "No message provided"
        }), 400

    if len(message.strip()) > MAX_MESSAGE_LENGTH:
        return jsonify({
            "error": "Message is too long."
        }), 400

    parsed = parse_message(message.strip())

    return jsonify({
        "original": message,
        "parsed": parsed,
    })


@task_bp.route("/reset", methods=["POST"])
def reset_context():
    clear_pending()
    session.pop("last_task", None)
    
    return jsonify({"ok": True})

def process_gui_action(message, pending, metadata):
    

    match = GUI_ACTION_RE.fullmatch(message)

    if not match or not valid_task_id(int(match.group(2))):
        metadata["intent"] = "invalid_gui_action"

        return reply("invalid_input", {
            "response": "Invalid task panel action."
        }, 400)

    verb, raw_id = match.groups()

    task_id = int(raw_id)

    intent = (
        "complete_task"
        if verb.lower() == "complete"
        else "delete_task"
    )

    metadata["intent"] = intent

    
    clear_pending()

    response = ID_ACTIONS[intent](task_id)

    if pending:
        payload = response.get_json()

        payload["response"] += (
            "<br><br>Your previous unfinished request was cancelled."
        )

        return replace_payload(response, payload)

    return response

def process_chat(message, metadata, input_method="chat"):
    

    pending, expired = get_pending()

    metadata["expired"] = expired

    
    if input_method == "gui_button":
        return process_gui_action(
            message,
            pending,
            metadata,
        )

    

    if is_cancel(message):

        if pending:
            metadata["intent"] = "cancel_pending"

            clear_pending()

            return reply("cancelled", {
                "response": (
                    "Okay, cancelled. "
                    "What else can I help with?"
                )
            })

        metadata["intent"] = "cancel_no_pending"

        if expired:
            return reply("expired", {
                "response": "The previous question timed out."
            })

        return reply("no_change", {
            "response": (
                "There is no unfinished operation to cancel."
            )
        })

    

    parsed = parse_message(message)

    metadata["intent"] = parsed["intent"]

    

    if parsed["intent"] == "negated_command":

        if pending:
            clear_pending()

            return reply("cancelled", {
                "response": (
                    "Understood. I won't make any changes. "
                    "Your unfinished request was cancelled."
                )
            })

        return reply("no_change", {
            "response": "Understood. I won't make any changes."
        })

    

    if pending:

        kind = classify_while_pending(
            pending,
            parsed,
            message,
        )

        if kind == "answer":

            metadata["intent"] = (
                f"{pending['intent']}_slot_fill"
            )

            return resolve_pending(
                pending,
                message,
            )

        if kind == "side":

            metadata["intent"] = (
                f"{parsed['intent']}_side_question"
            )

            touch_pending(pending)

            return with_reminder(
                dispatch(parsed, message),
                pending,
            )

        
        clear_pending()

    
    if parsed["refers_back"] and parsed["task_id"] is None:

        last = get_last_task()

        if not last:
            return reply("invalid_input", {
                "response": NO_CONTEXT_MSG
            })

        parsed["task_id"] = last["id"]

    

    return dispatch(parsed, message)


def finish_interaction(message, input_method, metadata, response):
    
    payload = response.get_json()
    outcome = payload["outcome"]

    if metadata.get("expired"):
        payload["pending_expired"] = True

        
        if outcome != "expired":
            payload["response"] = (
                "The previous question timed out.<br><br>"
                + payload["response"]
            )
            if outcome == "fallback":
                outcome = "expired"
                payload["outcome"] = outcome

    try:
        log_interaction(
            user_input=message,
            detected_intent=metadata["intent"],
            input_method=input_method,
            outcome=outcome,
        )
    except sqlite3.Error:
        
        current_app.logger.exception("Could not save an interaction log.")
        payload["logging_failed"] = True

    if trim_undo_history():
        payload["undo_trimmed"] = True

        payload["response"] += (
            "<br><br>Some undo history was removed "
            "to keep the session small."
        )

    return replace_payload(response, payload)



def validate_gui_task_data(data, partial=False):
    

    if not isinstance(data, dict):
        raise ValueError("Invalid request.")

    if partial and not any(
        field in data for field in ("title", "due_date")
    ):
        raise ValueError("Please provide a title or deadline to update.")

    title = None
    due = None

    
    if not partial or "title" in data:
        title = data.get("title")

        if not isinstance(title, str) or not title.strip():
            raise ValueError("Task title cannot be empty.")

        title = title.strip()

        if len(title) > 500:
            raise ValueError("Task title cannot exceed 500 characters.")

    
    if "due_date" in data:
        raw_due = data["due_date"]

        if raw_due is None or raw_due == "":
            if partial:
                raise ValueError(
                    "Omit the deadline field to keep the existing deadline."
                )
        else:
            if not isinstance(raw_due, str):
                raise ValueError("Invalid deadline.")

            raw_due = raw_due.strip()

            
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw_due):
                raw_due += " 23:59"

            if not re.fullmatch(
                r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}",
                raw_due
            ):
                raise ValueError(
                    "Use YYYY-MM-DD or YYYY-MM-DD HH:MM for the deadline."
                )

            try:
                datetime.strptime(raw_due, "%Y-%m-%d %H:%M")
            except ValueError:
                raise ValueError("Invalid deadline.")

            due = raw_due

    return title, due


def run_gui_action(intent, data, action, success_status=200):
    """
    Execute a GUI operation and record its research interaction.
    """

    message = json.dumps(data, ensure_ascii=False)

    metadata = {
        "intent": intent,
        "expired": False,
    }

    try:
        response = action()
        outcome = response.get_json()["outcome"]

        if outcome == "success":
            response.status_code = success_status

        elif outcome == "not_found":
            response.status_code = 404

        elif outcome == "no_change":
            response.status_code = 409

    except Exception:
        current_app.logger.exception("Could not process GUI action.")

        response = reply(
            "error",
            {"response": "Something went wrong while processing your request."},
            500,
        )

    return finish_interaction(
        message,
        "gui_button",
        metadata,
        response,
    )




@task_bp.route("/tasks", methods=["POST"])
def create_gui_task():
    data = request.get_json(silent=True)

    try:
        title, due = validate_gui_task_data(data)
    except ValueError as error:
        return reply(
            "invalid_input",
            {"response": str(error)},
            400,
        )

    return run_gui_action(
        intent="add_task",
        data={
            "title": title,
            "due_date": due,
        },
        action=lambda: do_add(title, due),
        success_status=201,
    )



@task_bp.route("/tasks/<int:task_id>", methods=["PATCH"])
def update_gui_task(task_id):

    if not valid_task_id(task_id):
        return reply(
            "invalid_input",
            {"response": "Invalid task ID."},
            400,
        )

    data = request.get_json(silent=True)

    try:
        title, due = validate_gui_task_data(data, partial=True)
    except ValueError as error:
        return reply(
            "invalid_input",
            {"response": str(error)},
            400,
        )

    changes = {"task_id": task_id}

    if title is not None:
        changes["title"] = title

    if due is not None:
        changes["due_date"] = due

    return run_gui_action(
        intent="edit_task",
        data=changes,
        action=lambda: handle_edit(
            task_id=task_id,
            title=title,
            due=due,
        ),
    )

@task_bp.route("/chat", methods=["POST"])
def chat():
    data = request.get_json(silent=True)

    if not isinstance(data, dict):
        return reply("invalid_input", {
            "response": "Invalid request."
        }, 400)

    message = data.get("message")

    if not isinstance(message, str) or not message.strip():
        return reply("invalid_input", {
            "response": "Please type something!"
        }, 400)

    message = message.strip()

    
    if len(message) > MAX_MESSAGE_LENGTH:
        return reply("invalid_input", {
            "response": (
                "Your message is too long. "
                "Please use up to 500 characters."
            )
        }, 400)

    
    source = data.get("source", "chat")

    input_method = (
        source
        if isinstance(source, str)
        and source in {"chat", "gui_button"}
        else "unknown"
    )

    metadata = {
        "intent": "unknown",
        "expired": False,
    }

    try:
        response = process_chat(
            message,
            metadata,
            input_method,
        )

    except Exception:
        current_app.logger.exception(
            "Could not process a chat interaction."
        )

        response = reply("error", {
            "response": (
                "Something went wrong while processing your request."
            )
        }, 500)

    return finish_interaction(
        message,
        input_method,
        metadata,
        response,
    )