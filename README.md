# NLP Productivity App — Task Assistant

**Thesis project:** Design and Development of a Human-Centered Task Management System with an Integrated Intelligent Assistant (Chatbot) in Python

## Overview

Task Assistant is a web-based productivity application that helps users organize and manage their tasks through two complementary interaction methods:

- A traditional graphical user interface (GUI) for direct task management.
- A natural-language chatbot for conversational task management.

Both interfaces operate on the same task database, allowing users to switch between graphical controls and natural-language commands without losing their task information.

The chatbot combines rule-based intent recognition with natural language processing (NLP) using spaCy and natural-language date interpretation using dateparser. It does not rely on a large language model (LLM) or an external generative AI API.

The application was developed as a thesis prototype to investigate how conversational interaction can support a more human-centered approach to personal productivity and task organization.

## Research objectives

The project aims to:

- Design and implement an accessible, usable task-management interface.
- Investigate how natural language can support everyday task-management activities.
- Compare traditional graphical interaction with conversational interaction.
- Explore the usefulness of contextual references and multi-turn conversations.
- Evaluate the application through automated software tests and a planned usability study.

The usability evaluation will examine task completion, errors, time on task, perceived ease of use, satisfaction and interaction preferences. These are evaluation objectives, not established research findings.

## Features

### Graphical user interface

- Add tasks through a form, with an optional due date and time.
- Edit existing task titles and deadlines.
- Mark tasks as completed or delete them directly from the task panel.
- View pending tasks, task IDs and deadlines.
- Identify overdue tasks with both visual and textual indicators.
- View the number of pending tasks.
- Refresh the task panel manually or automatically following interactions.
- Clear the chat and reset its conversational context without deleting tasks.
- Use the responsive interface with keyboard navigation, labeled controls and reduced-motion support.

### NLP chatbot

- Recognize task-management commands expressed in natural language.
- Create, list, search, count, complete, delete, rename and reschedule tasks.
- List tasks due today and overdue tasks.
- Extract task titles, task IDs and deadlines.
- Interpret relative dates and times, such as "tomorrow at 3 PM".
- Preserve meaningful words and capitalization in task titles.
- Provide greetings, help instructions and fallback suggestions.
- Ask follow-up questions when required information is missing.
- Support references such as "complete it" and "rename that to ...".
- Recognize cancellation and provide safeguards against ambiguous or negated mutation commands.
- Undo recent task changes, including supported changes made through the GUI.

### Conversational context

The application uses Flask sessions to maintain limited conversational state. For example:

```text
User: Add a task
Assistant: What should I add?
User: Call the doctor tomorrow
Assistant: Got it! I added 'Call the doctor'. [Due date confirmation]

User: Rename it to Call the clinic
Assistant: [Task update confirmation]

User: Undo
Assistant: [Undo confirmation]
```

A pending action can be suspended while the assistant answers a supported side question. Users can cancel an unfinished request, and the assistant can ask again when a response is invalid.

Default context settings:

| Setting | Value |
| --- | --- |
| Remembered task lifetime | 10 minutes |
| Pending-action inactivity timeout | 5 minutes |
| Maximum failed follow-up attempts | 2 |
| Maximum undo history | 5 changes |

These values are implementation choices and have not yet been validated through a usability study. Clearing the conversation resets the pending action and remembered task, but preserves undo history.

## Technology stack

| Component | Technology |
| --- | --- |
| Programming language | Python (tested with Python 3.11.9) |
| Web backend | Flask |
| NLP | spaCy with the `en_core_web_sm` English model |
| Date and time interpretation | dateparser |
| Data storage | SQLite |
| Frontend | HTML5, CSS3 and JavaScript |
| Automated testing | pytest |
| Version control | Git |

## System architecture

The project follows a layered architecture that separates presentation, HTTP request handling, natural-language processing, task operations and persistence.

```mermaid
flowchart TD
    U[User] --> GUI[Graphical task controls]
    U --> CHAT[Chat interface]
    GUI -->|Structured add/edit requests| API[Flask API / routes]
    GUI -->|Complete/delete commands| API
    CHAT -->|Natural-language messages| API
    API -->|Chat command parsing| NLP[spaCy and dateparser]
    NLP -->|Intent and extracted fields| API
    API <--> STATE[Conversational state and undo]
    API --> SERVICE[Task service]
    SERVICE --> DB[(SQLite: tasks and logs)]
    API -->|JSON responses| UI[Chat and task panel updates]
```

### Application layers

- **Presentation layer:** HTML, CSS and JavaScript provide the chat interface, task panel, add/edit forms and user feedback.
- **Routing layer:** Flask endpoints validate incoming requests, coordinate the NLP and service layers, maintain conversational context, and return JSON responses.
- **NLP layer:** spaCy supplies tokenization, lemmatization and named-entity recognition. Custom rules and regular expressions determine intents and extract task information. dateparser interprets supported date expressions.
- **Service layer:** Implements task creation, retrieval, search, completion, deletion, updates, restoration and interaction logging using parameterized SQL.
- **Persistence layer:** Manages SQLite connections, schema initialization, transactions and migrations.

GUI creation and editing use structured API requests rather than passing form values through the NLP parser. GUI completion and deletion currently reuse the chat command endpoint with an explicit GUI source. Both paths use the same task service and database.

## Project structure

Main application files:

```text
nlp-productivity-app/
├── README.md
└── thesis/
    ├── app.py
    ├── config.py
    ├── database.py
    ├── chatbot/
    │   └── chatbot_engine.py
    ├── models/
    │   └── task.py
    ├── routes/
    │   └── task_routes.py
    ├── services/
    │   └── task_service.py
    ├── static/
    │   ├── script.js
    │   └── style.css
    ├── templates/
    │   └── index.html
    └── tests/
        ├── test_chatbot.py
        ├── test_tasks.py
        ├── test_routes.py
        └── test_context.py
```

The SQLite database (`thesis/database.db`) is initialized when the application is started directly. Additional local files and generated directories are omitted from this diagram.

## Installation and setup

### 1. Prerequisites

- Python 3.11 (development and testing were performed with Python 3.11.9).
- A terminal or an IDE such as Visual Studio Code.
- A modern web browser.
- A local copy of the project.

Run all the following commands from the repository root, `nlp-productivity-app`.

### 2. Create and activate a virtual environment

Windows (PowerShell):

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

Linux/macOS:

```bash
python3 -m venv .venv
source .venv/bin/activate
```

### 3. Install dependencies

```bash
python -m pip install Flask spacy dateparser pytest
python -m spacy download en_core_web_sm
```

If the repository contains a maintained dependency file, use `python -m pip install -r requirements.txt` instead of installing individual packages. The spaCy English model must also be available.

SQLite and dataclasses are provided by Python's standard library.

### 4. Start the application

```bash
python thesis/app.py
```

Open [http://127.0.0.1:5000](http://127.0.0.1:5000) in your browser.

The application creates or initializes its local database automatically. Existing task and log data are preserved during the supported schema migration.

To initialize the database without starting the web server:

```bash
python thesis/database.py
```

## Usage

Use the task panel to add, edit, complete or delete tasks. Alternatively, enter a natural-language command in the chat interface.

| Operation | Example command |
| --- | --- |
| Create a task | `add buy groceries` |
| Create a dated task | `remind me to call the doctor tomorrow at 3 PM` |
| List pending tasks | `show tasks` |
| List tasks due today | `show tasks today` |
| List overdue tasks | `show overdue tasks` |
| Search tasks | `find dentist` |
| Count pending tasks | `how many tasks do I have` |
| Complete a task | `complete task 2` |
| Delete a task | `delete task 2` |
| Rename a task | `rename task 2 to Read CSS` |
| Reschedule a task | `reschedule task 2 to Friday` |
| Refer to a remembered task | `complete it` |
| Undo a change | `undo` |
| Cancel an unfinished request | `cancel` |
| Show instructions | `help` |

Replace example task IDs with the IDs visible in the task panel. Contextual references require a valid remembered pending task. Date-only deadlines are stored at 23:59; deadlines with explicit times use the supplied time when recognized.

## API endpoints

All task and chatbot endpoints are provided by the Flask blueprint registered under the `/api` prefix.

| Method | Endpoint | Purpose |
| --- | --- | --- |
| GET | `/` | Render the main web interface |
| GET | `/api/tasks` | Retrieve pending tasks, including deadlines, status and overdue information |
| POST | `/api/tasks` | Create a task directly through the GUI |
| PATCH | `/api/tasks/<task_id>` | Update a pending task's title and/or deadline |
| POST | `/api/chat` | Process a chat message or a GUI-generated complete/delete command |
| POST | `/api/reset` | Clear pending conversational state and remembered task |
| POST | `/api/test-nlp` | Inspect the results of NLP parsing for development and testing |

Example request bodies:

```json
{
  "title": "Read CSS",
  "due_date": "2027-01-15 15:00"
}
```

```json
{
  "title": "Read JavaScript"
}
```

```json
{
  "message": "show tasks",
  "source": "chat"
}
```

The first body is for task creation, the second is a partial task update and the third is for a chat request. An explicit `source` of `gui_button` identifies GUI-generated chat commands.

The direct task creation and editing endpoints return structured JSON responses with machine-readable outcomes. Successful creation returns HTTP 201 and a successful edit returns HTTP 200. Invalid input returns HTTP 400, an unavailable task returns HTTP 404, and unexpected processing failures return HTTP 500.

For task creation, the deadline may be omitted. For editing, an omitted field is left unchanged. Removing an existing deadline entirely is not currently supported.

## Database

The application uses a local SQLite database containing two main tables.

### tasks

| Field | Description |
| --- | --- |
| `id` | Unique task identifier (integer primary key) |
| `title` | Required task description |
| `due_date` | Optional deadline, normally stored as `YYYY-MM-DD HH:MM` |
| `status` | Task status: `pending` or `completed` |

Completed tasks remain in the database but are excluded from the pending-task list. Deletion removes the task record. Supported undo operations restore task snapshots or remove recently created pending tasks.

### logs

| Field | Description |
| --- | --- |
| `id` | Unique interaction identifier |
| `user_input` | Original chat input or normalized structured GUI request data |
| `detected_intent` | Recognized intent or effective operation |
| `timestamp` | SQLite-generated interaction timestamp (UTC) |
| `input_method` | Interaction source, such as `chat` or `gui_button` |
| `outcome` | Reported operation result |

Logs distinguish conversational requests and GUI operations to support research analysis. Examples of outcomes include `success`, `slot_prompt`, `fallback`, `not_found`, `cancelled`, `expired` and `error`.

Some rejected requests do not create an interaction log. Previously created databases may contain older rows with missing source or outcome values. A successful operation's outcome does not establish that the user's intended study task was completed correctly.

## Configuration and security

The application is intended for local development and controlled research testing.

| Environment variable | Purpose |
| --- | --- |
| `APP_ENV` | Application environment; defaults to `development` |
| `FLASK_DEBUG` | Enable or disable debugging; disabled by default |
| `SECRET_KEY` | Secret used for Flask session signing |

During local development, the application generates a new random secret at startup when no explicit secret is set. Restarting the process may therefore invalidate existing conversational sessions. For a stable local secret within the current PowerShell session, use:

```powershell
$env:SECRET_KEY = python -c "import secrets; print(secrets.token_hex(32))"
python thesis/app.py
```

Do not commit secret keys, real task data or research logs to version control.

The application includes input validation, parameterized SQL queries, escaped search wildcards, a request-size limit, configurable debug mode, and session-cookie security settings. Flask's default session cookies are signed, not encrypted. Production settings require an explicitly configured secret and HTTPS for secure cookies.

The prototype does not implement user authentication, per-user task isolation or full production-grade CSRF protection. Do not expose it directly to the public internet.

## Automated testing

The test suite includes unit and integration tests for NLP, task services, database behavior, API routes and conversational state. Database-backed tests use isolated temporary SQLite databases instead of modifying the application's normal task database.

Run the complete test suite from the repository root:

```bash
python -m pytest thesis/tests -v
```

Run individual test modules:

```bash
python -m pytest thesis/tests/test_chatbot.py -v
python -m pytest thesis/tests/test_tasks.py -v
python -m pytest thesis/tests/test_routes.py -v
python -m pytest thesis/tests/test_context.py -v
```

### Verified test results

| Test module | Scope | Passed |
| --- | --- | ---: |
| `test_chatbot.py` | Intent recognition, extraction, command collisions and linguistic edge cases | 176 |
| `test_tasks.py` | Task services, database operations, search, logging and restoration | 66 |
| `test_routes.py` | API behavior, validation, GUI operations, errors and integration | 167 |
| `test_context.py` | Multi-turn interaction, references, expiry, cancellation and undo | 81 |
| **Total** | | **490** |

All 490 automated tests passed in the developer's local environment. The newly implemented GUI functionality was also manually tested.

These results demonstrate that the tested behaviors meet their expected assertions. They do not establish complete code coverage, perfect NLP accuracy, security certification or usability.

## Usability evaluation

The planned evaluation will compare graphical task management with natural-language task management using equivalent scenarios such as adding, editing, completing and deleting tasks.

Potential evaluation measures:

- Task success rate, evaluated against the actual goal and final task state.
- Task completion time.
- Number of errors, retries and clarification requests.
- User satisfaction and perceived ease of use.
- Interaction-method preferences and qualitative feedback.

Interaction logs can supplement observed task results and questionnaires. They are not a complete record of user behavior and do not distinguish individual participants by themselves. A controlled study must separately identify sessions, define task start/end points and evaluate actual task success.

Because raw input and task descriptions may contain personal information, participants should be informed about what is recorded before taking part. Use fictional task content where possible, restrict access to research data and remove identifying information from exported results. Keep participants' task data and logs isolated or reset appropriately between study sessions.

No usability-study results are claimed at this stage.

## Current limitations

- The NLP system is designed for supported English-language task-management expressions. It does not understand unrestricted natural language.
- Intent and date recognition rely on heuristics and may fail on ambiguous inputs or unexpected phrasing.
- Conversational memory is limited to one remembered task, one pending operation and a bounded undo history.
- Session data and undo history are stored in signed cookies, subject to browser size limits.
- GUI and chatbot task operations share the database; separate accounts and participant-level access controls are not implemented.
- Deadlines use local server date/time conventions; there is no per-user timezone management.
- Editing cannot remove an existing deadline completely.
- Deadlines are stored and displayed, but the prototype does not send scheduled notifications.
- The GUI provides direct task CRUD controls. Some additional operations (such as natural-language queries, search and undo) are available through the chatbot rather than as dedicated GUI controls.

## Future work

- Conduct and analyze the usability study.
- Refine intent recognition using observed linguistic errors and user feedback.
- Improve deadline management and support removing existing deadlines.
- Add optional GUI search, filtering, and undo controls for closer interaction parity.
- Consider participant isolation, authentication and server-side conversational state if the application is extended beyond controlled local use.

## Project status

Core functional implementation, automated software testing and manual testing of the new GUI functionality have been completed. The next phase is academic documentation and usability evaluation.
