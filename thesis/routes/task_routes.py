from flask import Blueprint, request, jsonify, session
from datetime import datetime
from dataclasses import asdict
from services.task_service import (
    add_task, get_tasks, complete_task, delete_task, log_interaction,
    search_tasks, update_task, get_task, restore_task
)
from chatbot.chatbot_engine import (
    parse_message, extract_task_id, refers_to_previous, is_pure_command
)
import time



task_bp = Blueprint("tasks", __name__)

def format_due_date(due):
    if not due:
        return None

    try:
        return datetime.strptime(
            due, "%Y-%m-%d %H:%M"
        ).strftime("%d %b at %H:%M")
    except ValueError:
        return due

MAX_UNDO = 10

def remember_task(task_id, title):
    session["last_task"] = {"id": task_id, "title": title, "at": time.time()}


def forget_task(task_id):
    """Forget the remembered task, but only if it's the one that just went away."""
    last = session.get("last_task")
    if last and last["id"] == task_id:
        session.pop("last_task", None)


def remember_if_single(tasks):
    if len(tasks) == 1:
        remember_task(tasks[0].id, tasks[0].title)
    elif len(tasks) > 1:
        session.pop("last_task", None)  # "it" would be ambiguous

def push_undo(entry):
    stack = session.get("undo_stack", [])
    stack.append(entry)
    session["undo_stack"] = stack[-MAX_UNDO:]

def snapshot(task_id):
    task = get_task(task_id)
    return asdict(task) if task else None

CANCEL_WORDS = {"cancel", "nevermind", "never mind", "stop"}

LAST_TASK_TTL = 10 * 60   # seconds
PENDING_TTL = 5 * 60


def get_last_task():
    last = session.get("last_task")
    if last and time.time() - last.get("at", 0) > LAST_TASK_TTL:
        session.pop("last_task", None)
        return None
    return last


def get_pending():
    pending = session.get("pending")
    # a missing "at" (an old session cookie) counts as expired
    if pending and time.time() - pending.get("at", 0) > PENDING_TTL:
        session.pop("pending", None)
        return None
    return pending


def touch_pending(pending):
    pending["at"] = time.time()
    session["pending"] = pending  # reassign so Flask saves the change

NO_CONTEXT_MSG = (
    "I'm not sure which task you mean. "
    "Tell me its number, for example <b>complete task 2</b>."
)

READ_ONLY = {"show_tasks", "tasks_today", "show_overdue", "count_tasks", "help", "greeting"}
FREE_TEXT_SLOTS = {"title", "keyword"}
TARGETED = {"complete_task", "delete_task", "edit_task"}

def is_cancel(message):
    text = message.strip().lower().rstrip(".!")
    if text in CANCEL_WORDS:
        return True
    first = text.split()[0] if text else ""
    # "cancel that", "never mind it"; but not "cancel task 3"
    return first in {"cancel", "nevermind", "stop"} and refers_to_previous(text)

MAX_ATTEMPTS = 2


def classify_while_pending(pending, check, message):
    """What does this message mean while the bot waits for a missing slot?

    Returns "answer" (fills the slot), "side" (read-only question: answer it,
    keep waiting) or "command" (a new command: drop the pending action).
    """
    intent, slot = check["intent"], pending["slot"]

    if intent in ("unknown", "unknown_hint"):
        return "answer"

    # Free-text slots: only a clear command counts as one
    if slot in FREE_TEXT_SLOTS and intent != "add_task":
        targeted = intent in TARGETED and (
            check["task_id"] is not None or check["refers_back"]
        )
        new_search = slot == "keyword" and intent == "search_tasks" and check["task_title"]
        if not (targeted or new_search or is_pure_command(message)):
            return "answer"

    if intent == "search_tasks":
        return "side" if (check["task_title"] and slot == "task_id") else "command"

    return "side" if intent in READ_ONLY else "command"


def reminder_for(pending):
    slot = pending["slot"]
    if slot == "title":
        return "Still waiting: what should I add? (or say <b>cancel</b>)"
    if slot == "task_id":
        verb = "complete" if pending["intent"] == "complete_task" else "delete"
        return f"Still need a task number to {verb}. (or say <b>cancel</b>)"
    return "Still waiting for a search keyword. (or say <b>cancel</b>)"


def with_reminder(response, pending):
    payload = response.get_json()
    payload["response"] += "<br><br>" + reminder_for(pending)
    return jsonify(payload)

def set_pending(intent, slot, **data):
    session["pending"] = {"intent": intent, "slot": slot, "data": data,
                          "attempts": 0, "at": time.time()}



def clear_pending():
    session.pop("pending", None)


def do_complete(task_id):
    snap = snapshot(task_id)
    if complete_task(task_id):
        if snap:
            push_undo({"type": "restore", "task": snap,
                       "label": f"completing '{snap['title']}'"})
        forget_task(task_id)
        return jsonify({"response": f"Task {task_id} ('{snap['title']}') completed!" if snap
                        else f"Task {task_id} completed!"})
    return jsonify({"response": f"I couldn't find a task with ID {task_id}."})


def do_delete(task_id):
    snap = snapshot(task_id)
    if delete_task(task_id):
        if snap:
            push_undo({"type": "restore", "task": snap,
                       "label": f"deleting '{snap['title']}'"})
        forget_task(task_id)
        return jsonify({"response": f"Task {task_id} ('{snap['title']}') deleted." if snap
                        else f"Task {task_id} deleted."})
    return jsonify({"response": f"I couldn't find a task with ID {task_id}."})


def do_search(query):
    results = search_tasks(query)
    if not results:
        return jsonify({"response": f"No pending tasks match '{query}'."})

    remember_if_single(results)

    lines = []
    for t in results:
        line = f"• [ID: {t.id}] {t.title}"
        formatted = format_due_date(t.due_date)
        if formatted:
            line += f" (Due: {formatted})"
        lines.append(line)

    return jsonify({
        "response": f"Found {len(results)} task(s) matching '{query}':<br>" + "<br>".join(lines)
    })


ID_ACTIONS = {"complete_task": do_complete, "delete_task": do_delete}


def resolve_pending(pending, message):
    """Try to fill the missing slot with this message. Always returns a response."""
    intent, slot = pending["intent"], pending["slot"]

    if slot == "title":
        title = message.strip().capitalize()
        due = pending["data"].get("due")
        new_id = add_task(title, due)
        push_undo({"type": "remove", "id": new_id, "label": f"adding '{title}'"})
        remember_task(new_id, title)
        clear_pending()
        date_msg = f" Due: {format_due_date(due)}." if due else ""
        return jsonify({"response": f"Got it! I added '{title}'.{date_msg}"})

    if slot == "task_id":
        task_id = extract_task_id(message)
        if task_id is None and refers_to_previous(message):
            last = get_last_task()
            task_id = last["id"] if last else None
        if task_id is not None:
            clear_pending()
            return ID_ACTIONS[intent](task_id)

    if slot == "keyword":
        clear_pending()
        return do_search(message.strip().lower())

    # slot not filled: re-prompt, but give up after MAX_ATTEMPTS
    pending["attempts"] += 1
    if pending["attempts"] >= MAX_ATTEMPTS:
        clear_pending()
        return jsonify({"response": "I'll drop that for now. What else can I help with?"})

    session["pending"] = pending
    touch_pending(pending)
    return jsonify({"response": "I need a task number, for example <b>2</b>. (Say <b>cancel</b> to stop.)"})

@task_bp.route("/tasks", methods=["GET"])
def get_all_tasks():
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    tasks = get_tasks()
    return jsonify([
        {
            "id": t.id,
            "title": t.title,
            "due_date": t.due_date,
            "status": t.status,
            "overdue": bool(t.due_date and t.due_date < now)
        }
        for t in tasks
    ])


@task_bp.route("/test-nlp", methods=["POST"])
def test_nlp():
    data = request.get_json()
    message = data.get("message", "")
    if not message:
        return jsonify({"error": "No message provided"}), 400
    parsed = parse_message(message)
    return jsonify({"original": message, "parsed": parsed})

@task_bp.route("/reset", methods=["POST"])
def reset_context():
    clear_pending()
    session.pop("last_task", None)
    return jsonify({"ok": True})

@task_bp.route("/chat", methods=["POST"])
def chat():
    data = request.get_json()
    message = data.get("message")

    if not message:
        return jsonify({"response": "Please type something!"})

    pending = get_pending()

    # CANCEL: only meaningful while something is pending
    if is_cancel(message) and pending:
        clear_pending()
        log_interaction(message, "cancel_pending")
        return jsonify({"response": "Okay, cancelled. What else can I help with?"})

    # PENDING: the bot is waiting for a missing slot
    if pending:
        check = parse_message(message)
        kind = classify_while_pending(pending, check, message)

        if kind == "answer":
            log_interaction(message, f"{pending['intent']}_slot_fill")
            return resolve_pending(pending, message)

        if kind == "side":
            touch_pending(pending)
            log_interaction(message, f"{check['intent']}_side_question")
            return with_reminder(dispatch(check, message), pending)

        clear_pending()  # a new command replaces the unfinished one

    parsed = parse_message(message)
    log_interaction(message, parsed["intent"])

    # Phase 3: fill a missing task ID from conversational memory
    if parsed["refers_back"] and parsed["task_id"] is None:
        last = get_last_task()
        if not last:
            return jsonify({"response": NO_CONTEXT_MSG})
        parsed["task_id"] = last["id"]

    return dispatch(parsed, message)


def dispatch(parsed, message):
    """Run one parsed command and return its response."""
    intent = parsed["intent"]

    # ADD TASK
    if intent == "add_task":
        title = parsed["task_title"]
        due = parsed["due_date"]

        if not title:
            set_pending("add_task", "title", due=due)  # keeps the date if one was given
            return jsonify({"response": "What should I add?"})

        new_id = add_task(title, due)
        push_undo({"type": "remove", "id": new_id, "label": f"adding '{title}'"})
        remember_task(new_id, title)

        date_msg = ""
        formatted_date = format_due_date(due)

        if formatted_date:
            date_msg = f" Due: {formatted_date}."

        return jsonify({
            "response": f"Got it! I added '{title}'.{date_msg}"
        })
    
    #  COMPLETE TASK
    elif intent == "complete_task":
        task_id = parsed["task_id"]
        if task_id is None:
            set_pending("complete_task", "task_id")
            return jsonify({"response": "Which task ID would you like to complete? (e.g., <b>2</b>)"})
        return do_complete(task_id)

    #  GREETING
    elif intent == "greeting":
        return jsonify({
            "response": "Hello! I'm your task assistant. You can try:<br>• add buy groceries<br>• show tasks<br>• complete task 1<br>• delete task 2<br>• show tasks today"
        })

    #  DELETE TASK
    elif intent == "delete_task":
        task_id = parsed["task_id"]
        if task_id is None:
            set_pending("delete_task", "task_id")
            return jsonify({"response": "Which task ID would you like to delete? (e.g., <b>2</b>)"})
        return do_delete(task_id)

    

    #  TASKS DUE TODAY
    elif intent == "tasks_today":
        today = datetime.now().strftime("%Y-%m-%d")

        tasks = [
            t for t in get_tasks()
            if t.due_date and t.due_date.startswith(today)
        ]

        if not tasks:
            return jsonify({"response": "No tasks due today 🎉"})

        return jsonify({
            "response": "Today's tasks:<br>" +
                        "<br>".join([f"• [ID: {t.id}] {t.title}" for t in tasks])
        })

    
    # SHOW TASKS
    elif intent == "show_tasks":
        tasks = get_tasks()

        if not tasks:
            return jsonify({"response": "You have no pending tasks! 🎉"})

        remember_if_single(tasks)

        lines = []
        task_data_list = []

        for t in tasks:
            line = f"• [ID: {t.id}] {t.title}"
            formatted_date = format_due_date(t.due_date)

            if formatted_date:
                line += f" (Due: {formatted_date})"

            lines.append(line)
            task_data_list.append({
                "id": t.id,
                "title": t.title
            })

        return jsonify({
            "response": "Here are your tasks:<br>" + "<br>".join(lines),
            "tasks": task_data_list
        })
    
    elif intent == "help":
        return jsonify({
            "response": (
                "Here's what I understand:<br><br>"
                "• <b>add</b> [task] — add a new task<br>"
                "• <b>add</b> [task] <b>on/by</b> [date] — add with due date<br>"
                "• <b>show tasks</b> — list all pending tasks<br>"
                "• <b>show tasks today</b> — list tasks due today<br>"
                "• <b>complete task</b> [id] — mark a task as done<br>"
                "• <b>delete task</b> [id] — remove a task<br>"
                "• <b>how many tasks</b> — count pending tasks<br>"
                "• <b>find</b> [keyword] — search your tasks<br>"
                "• <b>rename task</b> [id] <b>to</b> [new title]<br>"
                "• <b>reschedule task</b> [id] <b>to</b> [date]<br>"
                "• <b>undo</b> — reverse your last change<br><br>"
                "• <b>complete it</b>, <b>delete that</b>, <b>rename it to</b> [title] — refer to the last task<br>"
                "You can also use the panel on the right to complete or delete tasks."
            )
        })

    elif intent == "count_tasks":
        tasks = get_tasks()
        count = len(tasks)
        if count == 0:
            return jsonify({"response": "You have no pending tasks! Great job."})
        elif count == 1:
            return jsonify({"response": "You have <b>1</b> pending task."})
        else:
            return jsonify({"response": f"You have <b>{count}</b> pending tasks."})

    # SEARCH TASKS
    elif intent == "search_tasks":
        query = parsed["task_title"]
        if not query:
            set_pending("search_tasks", "keyword")
            return jsonify({"response": "What would you like me to search for?"})
        return do_search(query)

    # OVERDUE TASKS
    elif intent == "show_overdue":
        now = datetime.now().strftime("%Y-%m-%d %H:%M")
        overdue = [t for t in get_tasks() if t.due_date and t.due_date < now]

        if not overdue:
            return jsonify({"response": "Nothing is overdue 🎉"})

        lines = [
            f"• [ID: {t.id}] {t.title} (Due: {format_due_date(t.due_date)})"
            for t in overdue
        ]
        return jsonify({"response": "Overdue tasks:<br>" + "<br>".join(lines)})

    elif intent == "unknown_hint":
        return jsonify({
            "response": (
                f"Did you want to add something? Try:<br>"
                f"• <b>add</b> {message}<br><br>"
                f"Or type <b>show tasks</b> to see your list."
            )
        })

    # EDIT TASK
    elif intent == "edit_task":
        task_id = parsed["task_id"]
        title = parsed["task_title"]
        due = parsed["due_date"]

        if title is None and due is None:
            return jsonify({
                "response": (
                    "What should I change it to?<br>"
                    "• <b>rename task</b> 2 <b>to</b> buy vegetables<br>"
                    "• <b>reschedule task</b> 2 <b>to</b> friday"
                )
            })

        snap = snapshot(task_id)
        if update_task(task_id, title=title, due_date=due):
            changes = []
            if title:
                changes.append(f"title is now '{title}'")
            if due:
                changes.append(f"due {format_due_date(due)}")

            if snap:
                push_undo({"type": "restore", "task": snap,
                           "label": f"editing '{snap['title']}'"})
                remember_task(task_id, title if title else snap["title"])
            return jsonify({"response": f"Task {task_id} updated: {', '.join(changes)}."})

        return jsonify({"response": f"I couldn't find a pending task with ID {task_id}."})

    
    # UNDO
    elif intent == "undo":
        stack = session.get("undo_stack", [])

        if not stack:
            return jsonify({"response": "There's nothing to undo."})

        entry = stack.pop()
        session["undo_stack"] = stack

        if entry["type"] == "remove":
            if not delete_task(entry["id"]):
                return jsonify({"response": "That task no longer exists, so there's nothing to undo."})
            forget_task(entry["id"])
        else:
            restore_task(entry["task"])
            remember_task(entry["task"]["id"], entry["task"]["title"])

        return jsonify({"response": f"Undid {entry['label']}."})
    
    # DEFAULT FALLBACK
    return jsonify({
        "response": (
            "I didn't quite understand that.<br><br>"
            "Here's what I can do:<br>"
            "• <b>add</b> buy groceries<br>"
            "• <b>show</b> tasks<br>"
            "• <b>complete</b> task 1<br>"
            "• <b>delete</b> task 3<br>"
            "• <b>show</b> tasks today"
        )
    })
