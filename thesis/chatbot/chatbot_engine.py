import spacy
import dateparser
from datetime import datetime
import re

nlp = None

def get_nlp():
    global nlp
    if nlp is None:
        nlp = spacy.load("en_core_web_sm")
    return nlp

STRONG_ADD = {"add", "remind", "create", "schedule"}
WEAK_ADD = {"need", "want"}

EDIT_WORDS = {"rename", "edit", "update", "change", "reschedule", "move"}
DATE_EDIT_WORDS = {"reschedule", "move", "due", "date", "deadline"}

def extract_task_id(text):
    match = re.search(r"\d+", text)
    return int(match.group()) if match else None


def _fill_edit_task(text, words, data, task_id):
    data["intent"] = "edit_task"
    data["task_id"] = task_id

    match = re.search(r"\bto\b\s+(.+)$", text.lower().strip().rstrip(".!?"))
    if not match:
        return

    new_value = match.group(1).strip()

    if words & DATE_EDIT_WORDS:
        parsed = dateparser.parse(
            new_value,
            settings={"PREFER_DATES_FROM": "future", "RELATIVE_BASE": datetime.now()}
        )
        if parsed:
            data["due_date"] = parsed.strftime("%Y-%m-%d %H:%M")
    else:
        data["task_title"] = new_value.capitalize()

def _fill_add_task(doc, data):
    data["intent"] = "add_task"
    date_words = set()

    for ent in doc.ents:
        if ent.label_ in ("DATE", "TIME"):
            parsed_date = dateparser.parse(
                ent.text,
                settings={
                    "PREFER_DATES_FROM": "future",
                    "RELATIVE_BASE": datetime.now()
                }
            )
            if parsed_date:
                data["due_date"] = parsed_date.strftime("%Y-%m-%d %H:%M")
            date_words.update(ent.text.lower().split())

    date_words.update({
        "today", "tomorrow", "tonight", "next", "this", "in", "am", "pm"
    })

    filler_words = {
        "add", "remind", "me", "to", "create", "schedule", "need", "want", "i",
        "a", "task", "please", "could", "you", "for", "at", "by", "on", "my", "list"
    }

    task_words = [
        token.text for token in doc
        if token.text not in filler_words
        and token.text not in date_words
        and not token.is_punct
    ]

    if task_words:
        data["task_title"] = " ".join(task_words).capitalize()

def parse_message(user_input):
    doc = get_nlp()(user_input.lower())

    extracted_data = {
        "intent": "unknown",
        "task_title": None,
        "task_id": None,
        "due_date": None
    }

    words = {t.lemma_ for t in doc} | {t.text for t in doc}
    task_id = next((int(t.text) for t in doc if t.text.isdigit()), None)
    has_ref = task_id is not None or "task" in words

    # 1. COUNT TASKS
    if words & {"many", "count", "total"} and "task" in words:
        extracted_data["intent"] = "count_tasks"

    # 2. HELP
    elif words & {"help", "how", "command", "instruction", "guide"}:
        extracted_data["intent"] = "help"

    # 3. STRONG ADD
    elif words & STRONG_ADD:
        _fill_add_task(doc, extracted_data)

    # 3a. UNDO
    elif "undo" in words:
        extracted_data["intent"] = "undo"

    # 3b. EDIT TASK (needs an ID and the word "task")
    elif words & EDIT_WORDS and task_id is not None and "task" in words:
        _fill_edit_task(user_input, words, extracted_data, task_id)

    # 4. COMPLETE TASK
    elif words & {"complete", "finish", "done", "mark", "close"} and has_ref:
        extracted_data["intent"] = "complete_task"
        extracted_data["task_id"] = task_id

    # 5. DELETE TASK
    elif words & {"delete", "remove", "cancel", "drop", "erase"} and has_ref:
        extracted_data["intent"] = "delete_task"
        extracted_data["task_id"] = task_id

    # 6. SEARCH TASKS
    elif words & {"find", "search"}:
        extracted_data["intent"] = "search_tasks"

        search_fillers = {
            "find", "search", "for", "task", "tasks", "my", "me", "the",
            "a", "please", "with", "containing", "about"
        }
        query_words = [
            token.text for token in doc
            if token.text not in search_fillers
            and not token.is_punct
        ]
        if query_words:
            extracted_data["task_title"] = " ".join(query_words)

    # 7. OVERDUE TASKS 
    elif "overdue" in words:
        extracted_data["intent"] = "show_overdue"

    # 8. TASKS TODAY
    elif "today" in words:
        extracted_data["intent"] = "tasks_today"

    # 9. SHOW TASKS
    elif (
        words & {"show", "list", "display", "see", "view"}
        or ("what" in words and "task" in words)
    ):
        extracted_data["intent"] = "show_tasks"

    # 10. WEAK ADD
    elif words & WEAK_ADD:
        _fill_add_task(doc, extracted_data)

    # 11. GREETING
    elif words & {
        "hi", "hello", "hey", "morning", "afternoon",
        "evening", "sup", "howdy"
    }:
        extracted_data["intent"] = "greeting"

    # FALLBACK HINT
    if extracted_data["intent"] == "unknown" and len(doc) >= 2:
        extracted_data["intent"] = "unknown_hint"

    return extracted_data
