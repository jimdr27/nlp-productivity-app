import re
from datetime import datetime
from functools import lru_cache

import dateparser
import spacy


# ============================================================
# NLP MODEL
# ============================================================

nlp = None


def get_nlp():
    global nlp
    if nlp is None:
        nlp = spacy.load("en_core_web_sm")
    return nlp


@lru_cache(maxsize=128)
def get_doc(lowered_text):
    """Reuse recently processed spaCy documents."""
    return get_nlp()(lowered_text)


# ============================================================
# VOCABULARY
# ============================================================

STRONG_ADD = {"add", "remind", "create", "schedule"}
WEAK_ADD = {"need", "want"}

EDIT_WORDS = {
    "rename", "edit", "update", "change", "reschedule",
    "move", "postpone", "delay", "retitle",
}
DATE_EDIT_WORDS = {
    "reschedule", "postpone", "delay", "move",
    "due", "date", "deadline",
}
TITLE_EDIT_WORDS = {"rename", "retitle"}

COMPLETE_WORDS = {"complete", "finish", "done", "mark", "close"}
DELETE_WORDS = {"delete", "remove", "cancel", "drop", "erase"}
HELP_WORDS = {"help", "command", "instruction", "guide"}

COMMAND_VOCAB = {
    "show", "list", "display", "see", "view",
    "what", "what's", "whats", "do", "i", "have",
    "my", "the", "all", "any", "a", "an", "me",
    "please", "is", "are", "there", "of", "number",
    "task", "tasks", "pending", "today", "overdue",
    "how", "many", "count", "total", "help",
    "hi", "hello", "hey", "undo", "complete",
    "finish", "done", "mark", "close", "delete",
    "remove", "drop", "erase", "it", "that", "this",
    "one", "last", "previous", "latest", "recent",
    "same", "find", "search", "rename", "edit",
    "update", "change", "reschedule", "move",
    "postpone", "delay", "retitle", "cancel",
}


# ============================================================
# REGULAR EXPRESSIONS
# ============================================================

# References to a previously mentioned task. "that report" is NOT a
# reference: this/that only count when followed by the end of the
# message, punctuation, or a small set of function words.
REF_PATTERN = re.compile(
    r"\b(?:"
    r"it(?!['’]s)"
    r"|(?:that|this)(?:\s+(?:task|one))?"
    r"(?=\s*(?:$|[.,!?]|to\b|please\b|now\b|done\b|finished\b|completed?\b"
    r"|as\b|for\b|from\b|off\b|and\b|then\b|too\b))"
    r"|(?:the\s+)?(?:previous|last|latest|recent|same)\s+(?:task|one)"
    r"|(?:the\s+)?(?:task|one)\s+i\s+(?:just\s+)?(?:added|created|made)"
    r")\b",
    re.IGNORECASE,
)

HELP_RE = re.compile(
    r"^\s*(?:(?:please|can you|could you)\s+)?(?:"
    r"help\b"
    r"|how\s+(?:do|can|should|would)\s+(?:i|we|you)\b"
    r"|how\s+to\b"
    r"|what\s+(?:can\s+you|commands|else\s+can)\b"
    r"|(?:show|list|give)(?:\s+me)?(?:\s+(?:the|your|all))?"
    r"\s+(?:commands|instructions|guide)\b"
    r")",
    re.IGNORECASE,
)

# Words that separate "which task" from "the new value".
# ("due" is deliberately NOT here: "update task 2 due date to friday"
# must keep "due date" in the head.)
SEPARATOR = re.compile(
    r"\b(?:to|for|on|by|until|at|in|as|into)\b", re.IGNORECASE
)
TITLE_SEPARATOR = re.compile(r"\b(?:to|as|into)\b", re.IGNORECASE)

# "rename 2 to buy milk": an edit word, then an ID, then a separator.
# Stricter than "any number + any separator", so "move 2 meetings to
# friday" is not an edit.
EDIT_SHORT = re.compile(
    r"\s*(?:" + "|".join(sorted(EDIT_WORDS)) + r")\s+#?\d+\s+(?:to|as|into)\b"
)

LEADING_COMMAND = re.compile(
    r"^\s*(?:(?:please|kindly|could\s+you|can\s+you|would\s+you)\s+)*"
    r"(?:remind\s+me(?:\s+to)?|add|create|schedule"
    r"|(?:i\s+)?(?:need|want)(?:\s+to)?)\b"
    r"(?:\s+(?:a|an|new)\b)*"
    r"(?:\s+(?:task|reminder|todo|to-do)\b)?"
    r"(?:\s+(?:to|called|named)\b)?"
    r"(?:\s+(?:my|the)\s+(?:task\s+|to-?do\s+)?(?:list|tasks)\b)?"
    r"\s*[:,\-]?\s*",
    re.IGNORECASE,
)

TRAILING_LIST = re.compile(
    r"\s+(?:(?:to|on|in)\s+)?(?:my|the)\s+"
    r"(?:task\s+|to-?do\s+)?(?:list|tasks)\s*$",
    re.IGNORECASE,
)

TRAILING_POLITE = re.compile(
    r"[\s,]*\b(?:please|thanks|thank\s+you)\s*$", re.IGNORECASE
)

DATE_WORD_RE = re.compile(r"\b(?:today|tomorrow|tonight)\b", re.IGNORECASE)

TIME_HINT_RE = re.compile(
    r"\b(?:"
    r"\d{1,2}(?::\d{2})?\s*(?:am|pm)"
    r"|\d{1,2}:\d{2}"
    r"|at\s+\d{1,2}"
    r"|noon|midnight"
    r"|\d+\s*(?:minutes?|mins?|hours?|hrs?)"
    r")\b",
    re.IGNORECASE,
)

LEADING_CONNECTOR = re.compile(
    r"\b(?:on|by|at|for|before|until|due|in)\s+$", re.IGNORECASE
)

WEAK_ADD_RE = re.compile(
    r"^\s*(?:i\s+)?(?:need|want)\s+to\b",
    re.IGNORECASE,
)

# ============================================================
# BASIC HELPERS
# ============================================================

def is_pure_command(text):
    """True if every word is command vocabulary, so it can't be a task title."""
    words = re.findall(r"[a-z0-9']+", text.lower())
    return bool(words) and all(
        word in COMMAND_VOCAB or word.isdecimal() for word in words
    )


def refers_to_previous(text):
    """'it', 'that', 'this one', 'the last task', 'the task I just added'."""
    return bool(REF_PATTERN.search(text.lower()))


def extract_task_id(text):
    """
    Task ID from the part of the message before the separator word.
    Prefers 'task 3' / 'task #3', otherwise the first number.
    """
    lowered = text.lower()
    separator = SEPARATOR.search(lowered)
    head = lowered[:separator.start()] if separator else lowered

    match = re.search(r"\btask\s+#?(\d+)\b", head)
    if match:
        return int(match.group(1))

    match = re.search(r"\b\d+\b", head)
    return int(match.group()) if match else None


def _upper_first(text):
    """Capitalize only the first character; keep the user's other casing."""
    text = re.sub(r"\s+", " ", text).strip(" ,.;:!?-")
    return text[:1].upper() + text[1:] if text else None


# ============================================================
# DATE EXTRACTION
# ============================================================

def parse_due_date(text):
    """
    'tomorrow 3pm' -> 'YYYY-MM-DD 15:00'
    'friday'       -> 'YYYY-MM-DD 23:59'  (date-only deadlines end at 23:59,
                                           so "due today" isn't overdue yet)
    """
    if not text or not text.strip():
        return None

    parsed = dateparser.parse(
        text,
        settings={
            "PREFER_DATES_FROM": "future",
            "RELATIVE_BASE": datetime.now(),
        },
    )
    if not parsed:
        return None

    if TIME_HINT_RE.search(text.lower()):
        return parsed.strftime("%Y-%m-%d %H:%M")
    return parsed.strftime("%Y-%m-%d 23:59")


def _date_spans(doc, text):
    """DATE/TIME entities plus today/tomorrow/tonight; adjacent ones merged."""
    raw = [
        (ent.start_char, ent.end_char)
        for ent in doc.ents
        if ent.label_ in ("DATE", "TIME")
    ]

    for match in DATE_WORD_RE.finditer(text):
        if not any(s <= match.start() < e for s, e in raw):
            raw.append((match.start(), match.end()))

    raw.sort()

    merged = []
    for start, end in raw:
        if merged:
            gap = text[merged[-1][1]:start].strip()
            if gap in ("", ",", "at", "on", "@"):
                merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
                continue
        merged.append((start, end))

    return merged


def extract_due_date(doc, text):
    """
    Returns (due_date, (start, end)). The span is what should be removed
    from the title and includes a leading connector ("on", "by", "in"...).
    Only "in" is passed to dateparser ("in 2 hours"); the bare span is
    the fallback for everything else.
    """
    for start, end in _date_spans(doc, text):
        connector = LEADING_CONNECTOR.search(text[:start])
        span_start = connector.start() if connector else start

        candidates = []
        if connector and connector.group().strip() == "in":
            candidates.append(text[span_start:end])
        candidates.append(text[start:end])

        for candidate in candidates:
            due = parse_due_date(candidate)
            if due:
                return due, (span_start, end)

    return None, None


# ============================================================
# TITLE EXTRACTION
# ============================================================

def _clean_title(text, strip_command=True):
    """
    Remove the command phrase and trailing list/politeness words.
    Interior words such as 'in' or 'for' are kept. With
    strip_command=False (answers to "What should I add?") the text is
    only tidied, never stripped.
    """
    if strip_command:
        text = text.rstrip(" \t.,;:!?")
        text = LEADING_COMMAND.sub("", text, count=1)
        text = TRAILING_LIST.sub("", text)
        text = TRAILING_POLITE.sub("", text)
    return _upper_first(text)


def extract_task_details(text, doc=None, strip_command=True):
    """
    Reusable helper: raw user text -> (task_title, due_date).
    Keeps the user's original capitalization.
    """
    lowered = text.lower()
    source = text if len(lowered) == len(text) else lowered

    if doc is None:
        doc = get_doc(lowered)

    due, span = extract_due_date(doc, lowered)
    if span:
        start, end = span
        source = source[:start] + " " + source[end:]

    return _clean_title(source, strip_command), due


# ============================================================
# INTENT HELPERS
# ============================================================

def add_is_leading(doc):
    """True if an add verb comes before any other action verb."""
    other = EDIT_WORDS | COMPLETE_WORDS | DELETE_WORDS | {"undo"}

    for token in doc:
        forms = {token.lemma_.lower(), token.text.lower()}
        if forms & STRONG_ADD:
            return True
        if forms & other:
            return False

    return False


def _fill_add_task(user_input, doc, data):
    data["intent"] = "add_task"
    data["task_title"], data["due_date"] = extract_task_details(user_input, doc)


def _fill_edit_task(user_input, data, task_id):
    """
    Decide whether the user is renaming or rescheduling.

        rename task 2 to Read CSS        -> title
        reschedule task 2 to friday      -> due_date
        reschedule task 2 friday         -> due_date (no separator)
        change task 2 to tomorrow        -> due_date (value parses as a date)
        rename task 2 to May             -> title    (rename never means date)
        update task 2: buy milk          -> title    (colon form)
    """
    data["intent"] = "edit_task"
    data["task_id"] = task_id

    lowered = user_input.lower().rstrip(" .!?")
    source = user_input if len(user_input.lower()) == len(user_input) else user_input.lower()

    separator = SEPARATOR.search(lowered)
    head = lowered[:separator.start()] if separator else lowered
    head_words = set(re.findall(r"[a-z]+", head))

    if separator:
        tail = (
            lowered[separator.start():]      # keep "in" -> "in 2 days"
            if separator.group() == "in"
            else lowered[separator.end():]
        )
    else:                                    # "reschedule task 3 friday"
        anchor = re.search(r"\b\d+\b", lowered) or re.search(r"\bit\b", lowered)
        tail = lowered[anchor.end():] if anchor else ""
    tail = tail.strip()

    parsed_date = parse_due_date(tail) if tail else None

    is_date_edit = bool(head_words & DATE_EDIT_WORDS) or (
        parsed_date is not None and not head_words & TITLE_EDIT_WORDS
    )

    if is_date_edit:
        data["edit_field"] = "due_date"
        data["due_date"] = parsed_date
        return

    data["edit_field"] = "title"
    title_separator = TITLE_SEPARATOR.search(lowered)
    if title_separator:
        data["task_title"] = _upper_first(source[title_separator.end():])
    else:
        colon = re.search(r":\s*(.+)$", source)
        if colon:
            data["task_title"] = _upper_first(colon.group(1))


# ============================================================
# MAIN MESSAGE PARSER
# ============================================================

def parse_message(user_input):
    """Return the detected intent and any extracted task data."""
    text = user_input.lower()
    doc = get_doc(text)

    extracted_data = {
        "intent": "unknown",
        "task_title": None,
        "task_id": None,
        "due_date": None,
        "refers_back": False,
        "edit_field": None,
    }

    words = {t.lemma_.lower() for t in doc} | {t.text.lower() for t in doc}

    task_id = extract_task_id(text)
    refers_back = task_id is None and refers_to_previous(text)
    has_ref = task_id is not None or "task" in words or refers_back

    delete_words = DELETE_WORDS - {"cancel"} if refers_back else DELETE_WORDS

    has_add = add_is_leading(doc)
    is_help = bool(HELP_RE.search(text)) or (
        bool(words & HELP_WORDS) and not has_add and len(doc) <= 4
    )

    # COUNT TASKS
    if words & {"many", "count", "total"} and "task" in words:
        extracted_data["intent"] = "count_tasks"

    # HELP
    elif is_help:
        extracted_data["intent"] = "help"

    # EXPLICIT ADD
    elif has_add:
        _fill_add_task(user_input, doc, extracted_data)

    # UNDO
    elif "undo" in words:
        extracted_data["intent"] = "undo"

    # EDIT TASK
    elif words & EDIT_WORDS and (
        "task" in words
        or refers_back
        or EDIT_SHORT.match(text)
    ):
        _fill_edit_task(user_input, extracted_data, task_id)
        extracted_data["refers_back"] = refers_back

    # COMPLETE TASK
    elif words & COMPLETE_WORDS and has_ref:
        extracted_data["intent"] = "complete_task"
        extracted_data["task_id"] = task_id
        extracted_data["refers_back"] = refers_back

    # DELETE TASK
    elif words & delete_words and has_ref:
        extracted_data["intent"] = "delete_task"
        extracted_data["task_id"] = task_id
        extracted_data["refers_back"] = refers_back

    # SEARCH TASKS
    elif words & {"find", "search"}:
        extracted_data["intent"] = "search_tasks"

        search_fillers = {
            "find", "search", "for", "task", "tasks", "my", "me",
            "the", "a", "please", "with", "containing", "about",
        }
        query_words = [
            token.text for token in doc
            if token.text.lower() not in search_fillers and not token.is_punct
        ]
        if query_words:
            extracted_data["task_title"] = " ".join(query_words)

    # EXPLICIT WEAK ADD
    elif WEAK_ADD_RE.match(text):
        _fill_add_task(user_input, doc, extracted_data)

    # OVERDUE TASKS
    elif "overdue" in words:
        extracted_data["intent"] = "show_overdue"

    # TODAY'S TASKS
    elif "today" in words:
        extracted_data["intent"] = "tasks_today"

    # SHOW TASKS
    elif (
        words & {"show", "list", "display", "see", "view"}
        or ("what" in words and "task" in words)
    ):
        extracted_data["intent"] = "show_tasks"

    # WEAK ADD ("I need to call the doctor")
    elif words & WEAK_ADD:
        _fill_add_task(user_input, doc, extracted_data)

    # GREETING
    elif words & {
        "hi", "hello", "hey", "morning", "afternoon",
        "evening", "sup", "howdy",
    }:
        extracted_data["intent"] = "greeting"

    # UNKNOWN
    if extracted_data["intent"] == "unknown" and len(doc) >= 2:
        extracted_data["intent"] = "unknown_hint"

    return extracted_data