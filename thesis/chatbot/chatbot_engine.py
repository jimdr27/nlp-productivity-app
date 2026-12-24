import re
from datetime import datetime
from functools import lru_cache

import dateparser
import spacy



nlp = None


def get_nlp():
    global nlp
    if nlp is None:
        nlp = spacy.load("en_core_web_sm")
    return nlp


@lru_cache(maxsize=128)
def get_doc(text):
    
    return get_nlp()(text)



STRONG_ADD = {"add", "remind", "create", "schedule"}
WEAK_ADD = {"need", "want"}
EDIT_WORDS = {
    "rename", "edit", "update", "change", "reschedule",
    "move", "postpone", "delay", "retitle",
}
DATE_EDIT_WORDS = {"reschedule", "postpone", "delay", "move"}
TITLE_EDIT_WORDS = {"rename", "retitle"}
COMPLETE_WORDS = {"complete", "finish", "done", "mark", "close"}
DELETE_WORDS = {"delete", "remove", "cancel", "drop", "erase"}
SEARCH_WORDS = {"find", "search"}
HELP_WORDS = {"help", "command", "instruction", "guide"}
GREETING_WORDS = {
    "hi", "hello", "hey", "morning", "afternoon",
    "evening", "sup", "howdy",
}

COMMAND_VOCAB = (
    STRONG_ADD | WEAK_ADD | EDIT_WORDS | COMPLETE_WORDS | DELETE_WORDS
    | SEARCH_WORDS | HELP_WORDS | GREETING_WORDS | {
        "show", "list", "display", "see", "view", "get",
        "what", "what's", "whats", "do", "i", "have", "my", "the",
        "all", "any", "a", "an", "me", "please", "is", "are", "there",
        "of", "number", "task", "tasks", "pending", "today", "overdue",
        "how", "many", "count", "total", "undo", "it", "that", "this",
        "one", "last", "previous", "latest", "recent", "same",
        "can", "could", "would", "should", "you", "to", "as", "kindly",
        "commands", "instructions", "thanks", "thank", "due",
        "deadline", "date", "title", "new", "reminder", "reminders",
        "finished", "completed", "was", "been", "just", "added",
        "created", "made", "now", "done", "not",
    }
)


MAX_TASK_ID = 2**63 - 1


COURTESY_RE = re.compile(
    r"^(?:"
    r"(?:please|kindly|can\s+you|could\s+you|would\s+you)\b"
    r"|(?:hi|hello|hey|howdy)\b"
    r")[\s,:!\-]*",
    re.IGNORECASE,
)
WEAK_ADD_RE = re.compile(
    r"^(?:i\s+)?(?:need|want|would\s+like)\b(?:\s+to\b)?\s*",
    re.IGNORECASE,
)
PAST_COMPLETE_RE = re.compile(
    r"^i\s+(?:have\s+)?(?=(?:finished|completed|closed|done|marked)\b)",
    re.IGNORECASE,
)

HELP_RE = re.compile(
    r"^(?:help(?:\s+me)?(?:\s+please)?$"
    r"|help(?:\s+me)?\s+(?:with\s+(?:my\s+)?(?:tasks?|the\s+app|commands?)|"
    r"(?:add|complete|delete|rename|edit|show|list)\s+(?:a\s+|my\s+|the\s+)?tasks?)\b"
    r"|how\s+(?:do|can|should|would)\s+(?:i|we|you)\b"
    r"|how\s+to\b"
    r"|what\s+(?:can\s+you|commands|else\s+can)\b"
    r"|(?:show|list|give)(?:\s+me)?(?:\s+(?:the|your|all))?"
    r"\s+(?:commands|instructions|guide)\b"
    r"|(?:commands?|instructions?|guide)$)",
    re.IGNORECASE,
)
COUNT_RE = re.compile(
    r"^(?:how\s+many|count|total|(?:what\s+is\s+)?(?:the\s+)?number\s+of)"
    r"\s+(?:(?:all|my|the|pending|active|remaining)\s+)*tasks?"
    r"(?:\s+(?:do\s+i\s+have|are\s+(?:there|pending)|(?:i\s+have)))?$",
    re.IGNORECASE,
)
READ_RE = re.compile(
    r"^(?:show|list|display|see|view|get)\b"
    r"(?:\s+me\b)?\s*(?P<query>.*)$",
    re.IGNORECASE,
)
READ_TASKS_RE = re.compile(
    r"^(?:(?:all|my|the|any|pending|active|remaining|overdue|today's)\s+)*"
    r"(?:tasks?|task\s+list|to-?do\s+list|list)"
    r"(?:\s+(?:due\s+today|today|overdue|due|pending|remaining))?$",
    re.IGNORECASE,
)
WHAT_TASKS_RE = re.compile(
    r"^what\s+(?:(?:are|is)\s+)?(?:(?:my|the|pending|overdue)\s+)*"
    r"tasks?(?:\s+(?:do\s+i\s+have|are\s+there|are\s+due))?"
    r"(?:\s+(?:due\s+today|today|overdue|pending))?$",
    re.IGNORECASE,
)
WHAT_TODAY_RE = re.compile(
    r"^what\s+do\s+i\s+have\s+today$",
    re.IGNORECASE,
)
NEGATED_COMMAND_RE = re.compile(
    r"^(?:(?:i\s+)?(?:do\s+not|don['’]t|never|not)\s+"
    r"(?:(?:want|need)\s+to\s+)?"
    r"|(?:i\s+)?(?:want|need)\s+to\s+not\s+)"
    r"(?:" + "|".join(sorted(STRONG_ADD | EDIT_WORDS | COMPLETE_WORDS |
                            DELETE_WORDS | {"undo"})) + r")\b",
    re.IGNORECASE,
)


REF_PATTERN = re.compile(
    r"\b(?:"
    r"(?:the\s+)?(?:task|one)\s+i\s+(?:just\s+)?(?:added|created|made)"
    r"|(?:the\s+)?(?:previous|last|latest|recent|same)\s+(?:task|one)"
    r"|(?:that|this)\s+(?:task|one)"
    r"|it(?!['’]s)"
    r"|that|this"
    r")\b(?=\s*(?:$|[.,!?:]|to\b|as\b|for\b|on\b|by\b|at\b|in\b|"
    r"until\b|into\b|please\b|now\b|today\b|done\b|finished\b|completed\b))",
    re.IGNORECASE,
)


TASK_PREFIX_RE = re.compile(
    r"^(?:(?:the\s+)?task)\b(?:\s+number\b)?[ \t]*",
    re.IGNORECASE,
)
ID_RE = re.compile(r"^#?([0-9]{1,19})(?=$|\s|[:!?])")
EDIT_VALUE_RE = re.compile(
    r"^(?P<separator>to|as|into|for|on|by|until|at|in)\b\s*|^:\s*",
    re.IGNORECASE,
)
MULTIPLE_TARGET_RE = re.compile(
    r"^(?:and|or|,|&)\s*(?:(?:the\s+)?task\b|#?\d+|it\b|that\b|this\b)",
    re.IGNORECASE,
)
EDIT_FIELD_RE = re.compile(
    r"^(?P<field>due\s+date|deadline|date|title|name)\b\s*",
    re.IGNORECASE,
)
ACTION_SUFFIX_RE = re.compile(
    r"^(?:(?:as\s+done|done|please|now|today)\s*)*$", re.IGNORECASE,
)
DONE_RE = re.compile(
    r"^(?:is|was|has\s+been)\s+(?:done|completed|finished)$",
    re.IGNORECASE,
)
INVALID_NUMBER_RE = re.compile(r"^[#\s]*(?:[+\-−]?\d|number\b)", re.I)


ADD_DESCRIPTION_RE = re.compile(
    r"^(?:(?:(?:a|an|new)\s+)*"
    r"(?:task|reminder|todo|to-do)\b(?:\s+(?:to|called|named)\b)?\s*"
    r"|(?:to|called|named)\b\s*)?",
    re.IGNORECASE,
)
TRAILING_LIST = re.compile(
    r"\s+(?:(?:to|on|in)\s+)?(?:my|the)\s+"
    r"(?:task\s+|to-?do\s+)?(?:list|tasks)\s*$",
    re.IGNORECASE,
)
TRAILING_POLITE = re.compile(
    r"[\s,]*\b(?:please|thanks|thank\s+you)\s*$", re.IGNORECASE,
)
SEARCH_PREFIX_RE = re.compile(
    r"^(?:for\b\s*)?(?:(?:my|the|all|pending)\s+)*"
    r"tasks?\b(?:\s+(?:containing|about|with|for)\b\s*|\s*$)",
    re.IGNORECASE,
)




def _command_view(text, strip_past=True):
    
    offset = len(text) - len(text.lstrip())
    while True:
        match = COURTESY_RE.match(text[offset:])
        if not match:
            break
        offset += match.end()

    weak = WEAK_ADD_RE.match(text[offset:])
    if weak:
        offset += weak.end()
    elif strip_past:
        past = PAST_COMPLETE_RE.match(text[offset:])
        if past:
            offset += past.end()
    return offset, bool(weak)


def _leading_word(text):
    match = re.match(r"[a-z]+\b", text, re.IGNORECASE)
    return (match.group().lower(), match.end()) if match else ("", 0)


def _leading_verb(text, offset, doc=None):
    
    word, end = _leading_word(text[offset:])
    
    word = {
        "finished": "finish", "completed": "complete",
        "closed": "close", "marked": "mark",
    }.get(word, word)
    if doc is None:
        return word, end

    
    known = STRONG_ADD | EDIT_WORDS | COMPLETE_WORDS | DELETE_WORDS | SEARCH_WORDS
    if word in known or word == "undo":
        return word, end

    for token in doc:
        if token.idx == offset:
            return token.lemma_.lower(), end
        if token.idx > offset:
            break
    return word, end


def _is_negated_command(text):
    
    offset = len(text) - len(text.lstrip())
    while True:
        match = COURTESY_RE.match(text[offset:])
        if not match:
            break
        offset += match.end()
    return bool(NEGATED_COMMAND_RE.match(text[offset:]))


def is_pure_command(text):
    
    if _is_negated_command(text):
        
        return True
    offset, _ = _command_view(text)
    command = text[offset:].strip().rstrip(".!?").strip()
    if HELP_RE.match(command) or _query_intent(command):
        return True
    words = re.findall(r"[a-z0-9']+", text.lower())
    return bool(words) and all(
        word in COMMAND_VOCAB or word.isdecimal() for word in words
    )


def _upper_first(text):
    
    text = re.sub(r"\s+", " ", text).strip(" ,.;:!?-")
    return text[:1].upper() + text[1:] if text else None




def _parse_target(text):
    
    text = text.strip().rstrip(".!?").strip()
    reference = REF_PATTERN.match(text)
    if reference:
        return "reference", None, text[reference.end():].strip()

    prefix = TASK_PREFIX_RE.match(text)
    rest = text[prefix.end():].lstrip() if prefix else text
    match = ID_RE.match(rest)
    if match:
        task_id = int(match.group(1))
        if 0 < task_id <= MAX_TASK_ID:
            return "id", task_id, rest[match.end():].strip()
        return "invalid", None, ""

    if INVALID_NUMBER_RE.match(rest):
        return "invalid", None, ""

   
    if prefix:
        if not rest or EDIT_VALUE_RE.match(rest) or EDIT_FIELD_RE.match(rest):
            return "missing", None, rest
        if rest.lower() in {"one", "two", "three", "four", "five", "six",
                            "seven", "eight", "nine", "ten"}:
            return "missing", None, ""
        if ACTION_SUFFIX_RE.fullmatch(rest):
            return "missing", None, rest
        return "none", None, rest

    return ("missing" if not text else "none"), None, text


def _target_from_message(text):
    offset, _ = _command_view(text)
    command = text[offset:].strip()
    verb, end = _leading_verb(command, 0)
    if verb in EDIT_WORDS | COMPLETE_WORDS | DELETE_WORDS:
        return _parse_target(command[end:])
    return _parse_target(command)


def extract_task_id(text):
    
    kind, task_id, remainder = _target_from_message(text)
    if kind != "id" or MULTIPLE_TARGET_RE.match(remainder):
        return None
    offset, _ = _command_view(text)
    verb, _ = _leading_verb(text, offset)
    if verb in COMPLETE_WORDS | DELETE_WORDS and not ACTION_SUFFIX_RE.fullmatch(remainder):
        return None
    return task_id


def refers_to_previous(text):
    
    kind, _, _ = _target_from_message(text)
    return kind == "reference"




DATE_WORD_RE = re.compile(
    r"\b(?:today|tomorrow|tonight|"
    r"(?:(?:next|this)\s+)?(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday))\b",
    re.IGNORECASE,
)
TIME_HINT_RE = re.compile(
    r"\b(?:\d{1,2}(?::\d{2})?\s*(?:am|pm)"
    r"|\d{1,2}:\d{2}|at\s+\d{1,2}\b|noon|midnight"
    r"|\d+\s*(?:seconds?|secs?|minutes?|mins?|hours?|hrs?))\b",
    re.IGNORECASE,
)
CLOCK_RE = re.compile(
    r"\b(?:\d{1,2}(?::\d{2})?\s*(?:am|pm)"
    r"|\d{1,2}:\d{2}|noon|midnight)\b",
    re.IGNORECASE,
)
RELATIVE_RE = re.compile(
    r"\bin\s+\d+\s+(?:seconds?|secs?|minutes?|mins?|hours?|hrs?|"
    r"days?|weeks?|months?|years?)\b",
    re.IGNORECASE,
)
DATETIME_HINT_RE = re.compile(
    r"\b(?:today|tomorrow|tonight|yesterday|next|this|"
    r"monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
    r"january|february|march|april|may|june|july|august|september|"
    r"october|november|december|jan|feb|mar|apr|jun|jul|aug|sep|oct|nov|dec|"
    r"days?|weeks?|months?|years?)\b|\d{1,4}[-/]\d{1,2}",
    re.IGNORECASE,
)
LEADING_CONNECTOR = re.compile(
    r"\b(?:on|by|at|for|before|until|due|in)\s+$", re.IGNORECASE,
)


def parse_due_date(text):
    
    if not text or not text.strip():
        return None

    text = text.strip()
    
    if re.fullmatch(r"[+\-−]?\d+(?:\.\d+)?", text):
        return None

    parsed = dateparser.parse(
        text,
        languages=["en"],
        settings={
            "PREFER_DATES_FROM": "future",
            "RELATIVE_BASE": datetime.now(),
        },
    )
    if not parsed:
        return None
    if TIME_HINT_RE.search(text):
        return parsed.strftime("%Y-%m-%d %H:%M")
    return parsed.strftime("%Y-%m-%d 23:59")


def _date_spans(doc, text):
    
    raw = [
        (ent.start_char, ent.end_char)
        for ent in doc.ents if ent.label_ in ("DATE", "TIME")
    ]
    for pattern in (DATE_WORD_RE, CLOCK_RE, RELATIVE_RE):
        raw.extend((m.start(), m.end()) for m in pattern.finditer(text))

    merged = []
    for start, end in sorted(raw):
        if merged:
            old_start, old_end = merged[-1]
            gap = text[old_end:start].strip().lower() if start >= old_end else ""
            if start <= old_end or gap in ("", ",", "at", "on", "@"):
                merged[-1] = (old_start, max(old_end, end))
                continue
        merged.append((start, end))
    return merged


def extract_due_date(doc, text):
    
    for start, end in _date_spans(doc, text):
        connector = LEADING_CONNECTOR.search(text[:start])
        span_start = connector.start() if connector else start

        candidates = []
        if connector and connector.group().strip().lower() in {"in", "at"}:
            candidates.append(text[span_start:end])
        candidates.append(text[start:end])

        for candidate in candidates:
            due = parse_due_date(candidate)
            if due:
                return due, (span_start, end)

    return None, None




def _add_payload(text):
    
    offset, weak = _command_view(text)
    command = text[offset:]
    verb, end = _leading_word(command)

    
    explicit = verb in STRONG_ADD and (not weak or verb in {"add", "remind"})
    if weak and verb in {"create", "schedule"}:
        explicit = bool(re.match(
            r"\s*(?:(?:a|an|new)\s+)*(?:task|reminder|todo|to-do)\b",
            command[end:], re.I,
        ))
    if explicit:
        command = command[end:].lstrip(" \t:,-")
        if verb == "remind":
            command = re.sub(r"^me\b\s*(?:to\b\s*)?", "", command, flags=re.I)
        command = ADD_DESCRIPTION_RE.sub("", command, count=1)
    return command.lstrip(" \t:,-") if explicit or weak else text


def _clean_title(text, strip_command=True):
    if strip_command:
        text = _add_payload(text)
        text = text.rstrip(" \t.,;:!?")
        
        text = TRAILING_POLITE.sub("", text)
        text = TRAILING_LIST.sub("", text)
    return _upper_first(text)


def extract_task_details(text, doc=None, strip_command=True):
    
    if doc is None or doc.text != text:
        doc = get_doc(text)

    due, span = extract_due_date(doc, text)
    source = text
    if span:
        start, end = span
        source = text[:start] + " " + text[end:]

    return _clean_title(source, strip_command), due


def _fill_add_task(user_input, doc, data):
    data["intent"] = "add_task"
    data["task_title"], data["due_date"] = extract_task_details(user_input, doc)




def _fill_edit_task(verb, kind, task_id, remainder, data):
    data["intent"] = "edit_task"
    data["task_id"] = task_id
    data["refers_back"] = kind == "reference"

    field = "due_date" if verb in DATE_EDIT_WORDS else "title"
    explicit_field = verb in DATE_EDIT_WORDS | TITLE_EDIT_WORDS

    field_match = EDIT_FIELD_RE.match(remainder)
    if field_match and verb not in TITLE_EDIT_WORDS:
        name = field_match.group("field").lower()
        field = "title" if name in {"title", "name"} else "due_date"
        explicit_field = True
        remainder = remainder[field_match.end():].strip()

    separator = EDIT_VALUE_RE.match(remainder)
    if separator:
        connector = separator.group("separator") or ""
        value = remainder[separator.end():].strip()
        if (field == "due_date" or not explicit_field) and connector.lower() in {"in", "at"}:
            value = connector + " " + value
    else:
        value = remainder.strip() if field == "due_date" else ""

    value = TRAILING_POLITE.sub("", value).strip()
    parsed_date = None

    if explicit_field and field == "due_date":
        parsed_date = parse_due_date(value)
    elif not explicit_field and value and (
        DATETIME_HINT_RE.search(value) or TIME_HINT_RE.search(value)
    ):
        
        parsed_date = parse_due_date(value)
        if parsed_date:
            field = "due_date"

    data["edit_field"] = field
    if field == "due_date":
        data["due_date"] = parsed_date
    else:
        data["task_title"] = _upper_first(value)


def _query_intent(command):
    
    text = command.strip().rstrip(".!?").strip().lower()
    if COUNT_RE.fullmatch(text):
        return "count_tasks"

    if text in {"today", "overdue", "show", "list", "display", "view"}:
        return {"today": "tasks_today", "overdue": "show_overdue"}.get(
            text, "show_tasks"
        )

    query = READ_RE.match(text)
    if query:
        value = query.group("query").strip()
        if value not in {"today", "overdue", "all", "pending"} and not READ_TASKS_RE.fullmatch(value):
            return None
    elif not (
        WHAT_TASKS_RE.fullmatch(text)
        or WHAT_TODAY_RE.fullmatch(text)
        or READ_TASKS_RE.fullmatch(text)
    ):
        return None
    elif text in {"task", "tasks", "list", "task list", "to-do list", "todo list"}:
        
        return None

    if re.search(r"\boverdue\b", text):
        return "show_overdue"
    if re.search(r"\btoday\b", text):
        return "tasks_today"
    return "show_tasks"


def _search_query(text):
    
    text = text.strip()
    match = SEARCH_PREFIX_RE.match(text)
    if match:
        text = text[match.end():]
    else:
        text = re.sub(r"^for\b\s*", "", text, count=1, flags=re.I)
    text = TRAILING_POLITE.sub("", text).strip()
    return text or None


def add_is_leading(doc):
    
    offset, _ = _command_view(doc.text)
    verb, _ = _leading_verb(doc.text, offset, doc)
    return verb in STRONG_ADD




def parse_message(user_input):
    
    data = {
        "intent": "unknown",
        "task_title": None,
        "task_id": None,
        "due_date": None,
        "refers_back": False,
        "edit_field": None,
    }
    if not isinstance(user_input, str) or not user_input.strip():
        return data

    text = user_input.strip()
    if _is_negated_command(text):
        
        data["intent"] = "negated_command"
        return data

    doc = get_doc(text)
    offset, weak = _command_view(text)
    command = text[offset:].strip().rstrip(".!?").strip()
    verb, end = _leading_verb(text, offset, doc)
    body = command[end:].strip()

    
    if HELP_RE.match(command) and (not weak or command.lower() in HELP_WORDS):
        data["intent"] = "help"
        return data

    
    if verb in STRONG_ADD:
        _fill_add_task(text, doc, data)
        return data

    if verb == "undo" and not weak:
        data["intent"] = "undo"
        return data

    if verb in EDIT_WORDS | COMPLETE_WORDS | DELETE_WORDS:
        kind, task_id, remainder = _parse_target(body)
        has_target = kind in {"id", "reference", "missing", "invalid"}

        if verb in EDIT_WORDS and has_target and (
            not weak or kind in {"id", "reference"}
        ):
            # Reject ambiguous short edit commands such as
            # "move 2 meetings to Friday".
            if (
                kind == "id"
                and not TASK_PREFIX_RE.match(body)
                and remainder
                and not (
                    EDIT_VALUE_RE.match(remainder)
                    or EDIT_FIELD_RE.match(remainder)
                )
            ):
                data["intent"] = "unknown_hint"
                return data

            # Reject commands targeting multiple tasks.
            if MULTIPLE_TARGET_RE.match(remainder):
                data["intent"] = "unknown_hint"
                return data

            _fill_edit_task(verb, kind, task_id, remainder, data)
            return data

        if verb in COMPLETE_WORDS | DELETE_WORDS and has_target:
            
            if verb == "cancel" and kind in {"reference", "missing"}:
                pass
            elif (not weak or kind in {"id", "reference"}) and ACTION_SUFFIX_RE.fullmatch(remainder):
                data["intent"] = (
                    "complete_task" if verb in COMPLETE_WORDS else "delete_task"
                )
                data["task_id"] = task_id
                data["refers_back"] = kind == "reference"
                return data

    
    kind, task_id, remainder = _parse_target(command)
    if not weak and kind in {"id", "reference", "missing"} and DONE_RE.fullmatch(remainder):
        data["intent"] = "complete_task"
        data["task_id"] = task_id
        data["refers_back"] = kind == "reference"
        return data

    if verb in SEARCH_WORDS and (
        not weak or SEARCH_PREFIX_RE.match(body)
    ):
        data["intent"] = "search_tasks"
        
        data["task_title"] = _search_query(text[offset + end:])
        return data

    query_intent = _query_intent(command)
    if query_intent:
        data["intent"] = query_intent
        return data

    if weak:
        _fill_add_task(text, doc, data)
        return data

    if not command and re.search(r"\b(?:hi|hello|hey|howdy)\b", text, re.I):
        data["intent"] = "greeting"
    elif verb in GREETING_WORDS or re.fullmatch(
        r"good\s+(?:morning|afternoon|evening)", command, re.I
    ):
        data["intent"] = "greeting"
    elif re.match(r"^(?:hi|hello|hey|howdy)\b", text, re.I) and re.fullmatch(
        r"(?:there|friend)?", command, re.I
    ):
        data["intent"] = "greeting"
    elif len(doc) >= 2:
        data["intent"] = "unknown_hint"

    return data
