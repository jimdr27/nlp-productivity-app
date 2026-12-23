"use strict";

const WELCOME_MESSAGE = "Hello! I'm your task assistant.<br><br>"
    + "You can try:<br>"
    + "• add buy groceries tomorrow<br>"
    + "• show tasks<br>"
    + "• rename task 1 to Buy vegetables<br>"
    + "• complete task 1<br>"
    + "• show overdue tasks<br><br>"
    + "Type <b>help</b> for all commands.";

let busy = false;

function setStatus(state) {
    const labels = {
        checking: "Connecting…",
        online: "Connected",
        offline: "Offline",
        error: "Server error",
    };

    const status = document.getElementById("connection-status");
    status.dataset.state = state;
    document.getElementById("status-text").textContent = labels[state];
}

function setBusy(value, sending = false) {
    busy = value;

    const sendButton = document.getElementById("sendBtn");
    sendButton.disabled = value;
    sendButton.textContent = sending ? "Sending…" : "Send";
    document.getElementById("clearChat").disabled = value;
    document.getElementById("refreshTasks").disabled = value;

    // Serialize actions to avoid overlapping changes to Flask session cookies.
    document.querySelectorAll(".task-actions button").forEach(button => {
        button.disabled = value || button.dataset.invalidId === "true";
    });
}

function appendBotText(container, text) {
    // The Flask API uses only <br> and <b> for chat formatting.
    // Build these elements explicitly; render everything else as text.
    const fragments = String(text).split(
        /(<br\s*\/?>|<\/?b>|\r?\n)/gi
    );
    const parents = [container];

    for (const fragment of fragments) {
        const lower = fragment.toLowerCase();
        const parent = parents[parents.length - 1];

        if (/^<br\s*\/?>$/i.test(fragment) || /^\r?\n$/.test(fragment)) {
            parent.append(document.createElement("br"));
        } else if (lower === "<b>") {
            const strong = document.createElement("strong");
            parent.append(strong);
            parents.push(strong);
        } else if (lower === "</b>") {
            if (parents.length > 1) parents.pop();
        } else if (fragment) {
            parent.append(document.createTextNode(fragment));
        }
    }
}

function addMessage(type, text, source = "chat") {
    const chatbox = document.getElementById("chatbox");
    const message = document.createElement("div");
    message.className = type === "bot" ? "bot-message" : "user-message";

    if (type === "user" && source === "gui_button") {
        const label = document.createElement("span");
        label.className = "message-source";
        label.textContent = "Task panel";
        message.append(label);
    }

    const bubble = document.createElement("div");
    bubble.className = "bubble";

    if (type === "bot") {
        appendBotText(bubble, text);
    } else {
        bubble.textContent = String(text);
    }

    message.append(bubble);
    chatbox.append(message);
    chatbox.scrollTop = chatbox.scrollHeight;
}

class ApiError extends Error {
    constructor(message, status, payload = null) {
        super(message);
        this.name = "ApiError";
        this.status = status;
        this.payload = payload;
    }
}

async function fetchJSON(url, options = {}) {
    const response = await fetch(url, {
        credentials: "same-origin",
        cache: "no-store",
        ...options,
    });

    let payload;
    try {
        payload = await response.json();
    } catch {
        throw new ApiError("The server returned an invalid response.", response.status);
    }

    if (!response.ok) {
        const message = typeof payload?.response === "string"
            ? payload.response
            : "The request failed.";
        throw new ApiError(message, response.status, payload);
    }

    return payload;
}

function reportConnectionError(error) {
    if (error instanceof ApiError) {
        // An HTTP response means the server was reachable, even on failure.
        setStatus(error.status >= 500 || error.status < 400 ? "error" : "online");
    } else {
        setStatus("offline");
    }
}

function formatDueDate(value) {
    if (!value) return null;

    // The backend stores local wall-clock dates. Avoid converting them
    // through UTC or the browser's timezone.
    const match = String(value).match(
        /^(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}):(\d{2})(?::\d{2})?)?$/
    );
    if (!match) return String(value);

    const [, year, month, day, hours, minutes] = match;
    const months = [
        "Jan", "Feb", "Mar", "Apr", "May", "Jun",
        "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
    ];
    const monthName = months[Number(month) - 1];
    if (!monthName) return String(value);

    const date = Number(day) + " " + monthName + " " + year;
    return hours === undefined ? date : date + " · " + hours + ":" + minutes;
}

function createActionButton(action, task) {
    const complete = action === "complete";
    const button = document.createElement("button");
    button.type = "button";
    button.className = "action-btn " + (complete ? "complete-btn" : "delete-btn");
    button.textContent = complete ? "✓" : "×";

    const label = (complete ? "Complete" : "Delete") + " task #" + task.id;
    button.setAttribute("aria-label", label);
    button.title = label;

    // Avoid sending a rounded or invalid numeric identifier to the API.
    const validId = Number.isSafeInteger(task.id) && task.id > 0;
    button.dataset.invalidId = String(!validId);
    button.disabled = busy || !validId;

    if (validId) {
        button.addEventListener("click", () => {
            quickAction(action, task.id);
        });
    }

    return button;
}

function createTaskCard(task) {
    const card = document.createElement("article");
    card.className = "task-card";
    if (task.overdue === true) card.classList.add("overdue");

    const info = document.createElement("div");
    info.className = "task-info";

    const id = document.createElement("span");
    id.className = "task-id";
    id.textContent = "#" + task.id;

    const title = document.createElement("span");
    title.className = "task-title";
    title.textContent = task.title;

    const due = document.createElement("span");
    due.className = "task-due";
    due.textContent = task.due_date
        ? "Due: " + formatDueDate(task.due_date)
        : "No deadline";

    info.append(id, title, due);

    if (task.overdue === true) {
        const badge = document.createElement("span");
        badge.className = "overdue-label";
        badge.textContent = "Overdue";
        info.append(badge);
    }

    const actions = document.createElement("div");
    actions.className = "task-actions";
    actions.append(
        createActionButton("complete", task),
        createActionButton("delete", task)
    );

    card.append(info, actions);
    return card;
}

async function loadTasks() {
    const list = document.getElementById("task-list");
    const count = document.getElementById("task-count");
    const errorMessage = document.getElementById("task-error");

    list.setAttribute("aria-busy", "true");
    errorMessage.hidden = true;

    try {
        const tasks = await fetchJSON("/api/tasks");

        if (!Array.isArray(tasks)) {
            throw new ApiError("Invalid task list.", 200);
        }

        const cards = document.createDocumentFragment();

        if (tasks.length === 0) {
            const empty = document.createElement("p");
            empty.className = "empty-msg";
            empty.textContent = "No pending tasks";
            cards.append(empty);
        } else {
            for (const task of tasks) cards.append(createTaskCard(task));
        }

        list.replaceChildren(cards);
        count.textContent = String(tasks.length);
        setStatus("online");
        return true;
    } catch (error) {
        console.error("Could not load tasks:", error);
        reportConnectionError(error);
        errorMessage.textContent = "Could not refresh tasks. Displayed tasks may be out of date.";
        errorMessage.hidden = false;
        // Keep the last successfully loaded list instead of showing an
        // incorrect empty state when the request fails.
        return false;
    } finally {
        list.setAttribute("aria-busy", "false");
    }
}

async function quickAction(action, taskId) {
    if (!["complete", "delete"].includes(action)) return;
    if (!Number.isSafeInteger(taskId) || taskId <= 0) return;

    await sendMessage(action + " task " + taskId, "gui_button");
}

async function sendMessage(forcedMessage = null, source = "chat") {
    if (busy) return;

    const input = document.getElementById("userInput");
    const message = typeof forcedMessage === "string"
        ? forcedMessage.trim()
        : input.value.trim();

    if (!message) return;

    addMessage("user", message, source);

    // Clicking a task card should not erase a partially typed draft.
    if (source === "chat") input.value = "";

    setBusy(true, true);

    try {
        const data = await fetchJSON("/api/chat", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ message, source }),
        });

        if (typeof data?.response !== "string") {
            throw new ApiError("Invalid chat response.", 200);
        }

        setStatus("online");
        addMessage("bot", data.response);

        if (data.logging_failed === true) {
            // The action may have succeeded; do not encourage a retry.
            addMessage("bot", "The operation's research log could not be saved.");
            console.warn("The server reported a research logging failure.");
        }

        await loadTasks();
    } catch (error) {
        console.error("Chat request failed:", error);
        reportConnectionError(error);

        if (error instanceof ApiError && typeof error.payload?.response === "string") {
            addMessage("bot", error.payload.response);
        } else {
            addMessage(
                "bot",
                "I could not confirm the server's response. Refresh the task list before retrying."
            );
        }
    } finally {
        setBusy(false);
        input.focus();
    }
}

async function clearConversation() {
    if (busy) return;

    setBusy(true);

    try {
        const data = await fetchJSON("/api/reset", { method: "POST" });

        if (data?.ok !== true) {
            throw new ApiError("Context reset was not confirmed.", 200);
        }

        setStatus("online");

        // Clear the visible conversation only after a successful server reset.
        // The backend intentionally retains tasks and undo history.
        document.getElementById("chatbox").replaceChildren();
        addMessage("bot", "Chat cleared! How can I help you?");
    } catch (error) {
        console.error("Could not reset conversation:", error);
        reportConnectionError(error);
        addMessage(
            "bot",
            "I could not confirm that the conversation was reset. Your chat has been kept."
        );
    } finally {
        setBusy(false);
        document.getElementById("userInput").focus();
    }
}

async function refreshTaskList() {
    if (busy) return;
    setBusy(true);
    try {
        await loadTasks();
    } finally {
        setBusy(false);
    }
}

document.addEventListener("DOMContentLoaded", () => {
    const input = document.getElementById("userInput");
    const form = document.getElementById("input-area");

    addMessage("bot", WELCOME_MESSAGE);

    // A real form supports both Enter and clicking Send without
    // accidentally passing a MouseEvent as the forcedMessage argument.
    form.addEventListener("submit", event => {
        event.preventDefault();
        sendMessage();
    });

    document.getElementById("clearChat").addEventListener("click", clearConversation);
    document.getElementById("refreshTasks").addEventListener("click", refreshTaskList);

    input.focus();
    refreshTaskList();
});
