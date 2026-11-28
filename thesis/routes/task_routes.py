from flask import Blueprint, request, jsonify, session
from datetime import datetime
from services.task_service import add_task, get_tasks, complete_task, delete_task, log_interaction, search_tasks
from chatbot.chatbot_engine import parse_message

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

@task_bp.route("/chat", methods=["POST"])
def chat():
    data = request.get_json()
    message = data.get("message")

    if not message:
        return jsonify({"response": "Please type something!"})

    
    if message.strip().lower() in {"cancel", "nevermind", "never mind", "stop"}:
        if "pending_intent" in session:
            session.pop("pending_intent", None)
            log_interaction(message, "cancel_pending")
            return jsonify({"response": "Okay, cancelled. What else can I help with?"})
        

    
    if session.get("pending_intent") == "add_task":
        
        check = parse_message(message)
        if check["intent"] not in ("add_task", "unknown", "unknown_hint"):
            session.pop("pending_intent", None)
            
        else:
            title = message.strip().capitalize()
            add_task(title)
            session.pop("pending_intent", None)
            log_interaction(message, "add_task_slot_fill")
            return jsonify({"response": f"Got it! I added '{title}'."})

    parsed = parse_message(message)
    intent = parsed["intent"]
    log_interaction(message, intent)


    # ADD TASK
    if intent == "add_task":
        title = parsed["task_title"]
        due = parsed["due_date"]

        if not title:
            session["pending_intent"] = "add_task"
            return jsonify({"response": "What should I add?"})

        add_task(title, due)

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
            return jsonify({
                "response": "Which task ID would you like to complete? (e.g., 'complete task 2')"
            })

        if complete_task(task_id):
            return jsonify({"response": f"Task {task_id} completed!"})

        return jsonify({"response": f"I couldn't find a task with ID {task_id}."})

    #  GREETING
    elif intent == "greeting":
        return jsonify({
            "response": "Hello! I'm your task assistant. You can try:<br>• add buy groceries<br>• show tasks<br>• complete task 1<br>• delete task 2<br>• show tasks today"
        })

    #  DELETE TASK
    elif intent == "delete_task":
        task_id = parsed["task_id"]

        if task_id is None:
            return jsonify({
                "response": "Which task ID would you like to delete? (e.g., 'delete task 3')"
            })

        if delete_task(task_id):
            return jsonify({"response": f"Task {task_id} deleted."})

        return jsonify({"response": f"I couldn't find a task with ID {task_id}."})

    elif intent == "show_overdue":
        now = datetime.now().strftime("%Y-%m-%d %H:%M")
        tasks = [t for t in get_tasks() if t.due_date and t.due_date < now]
        if not tasks:
            return jsonify({"response": "Nothing is overdue 🎉"})
        lines = [f"• [ID: {t.id}] {t.title} (Due: {format_due_date(t.due_date)})" for t in tasks]
        return jsonify({"response": "Overdue tasks:<br>" + "<br>".join(lines)})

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
                        "<br>".join([f"• {t.title}" for t in tasks])
        })

    
    # SHOW TASKS
    elif intent == "show_tasks":
        tasks = get_tasks()

        if not tasks:
            return jsonify({"response": "You have no pending tasks! 🎉"})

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
                "• <b>how many tasks</b> — count pending tasks<br><br>"
                "• <b>find</b> [keyword] — search your tasks<br>"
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
            return jsonify({
                "response": "What would you like me to search for? (e.g., 'find dentist')"
            })

        results = search_tasks(query)

        if not results:
            return jsonify({"response": f"No pending tasks match '{query}'."})

        lines = []
        for t in results:
            line = f"• [ID: {t.id}] {t.title}"
            formatted_date = format_due_date(t.due_date)
            if formatted_date:
                line += f" (Due: {formatted_date})"
            lines.append(line)

        return jsonify({
            "response": f"Found {len(results)} task(s) matching '{query}':<br>" + "<br>".join(lines)
        })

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
