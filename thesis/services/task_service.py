from typing import List, Optional

from database import get_connection
from models.task import Task




def add_task(task_title: str, due_date: Optional[str] = None) -> int:
    task_title = task_title.strip()

    if not task_title:
        raise ValueError("Task title cannot be empty.")

    with get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO tasks (title, due_date) VALUES (?, ?)",
            (task_title, due_date)
        )
        return cursor.lastrowid




def get_tasks() -> List[Task]:
    with get_connection() as conn:
        rows = conn.execute("""
            SELECT id, title, due_date, status
            FROM tasks
            WHERE status = 'pending'
            ORDER BY id DESC
        """).fetchall()

        return [Task(**dict(row)) for row in rows]




def complete_task(task_id: int) -> bool:
    with get_connection() as conn:
        cursor = conn.execute(
            "UPDATE tasks SET status = 'completed' WHERE id = ? AND status = 'pending'",
            (task_id,)
        )
        return cursor.rowcount > 0




def delete_task(task_id: int) -> bool:
    with get_connection() as conn:
        cursor = conn.execute(
            "DELETE FROM tasks WHERE id = ? AND status = 'pending'",
            (task_id,)
        )
        return cursor.rowcount > 0




def log_interaction(
    user_input: str,
    detected_intent: str,
    input_method: str = "chat",
    outcome: Optional[str] = None
) -> None:

    with get_connection() as conn:
        conn.execute("""
            INSERT INTO logs (
                user_input,
                detected_intent,
                input_method,
                outcome
            )
            VALUES (?, ?, ?, ?)
        """, (
            user_input,
            detected_intent,
            input_method,
            outcome
        ))




def search_tasks(query: str) -> List[Task]:
    query = query.strip()

    if not query:
        return []

    
    escaped = (
        query.replace("!", "!!")
             .replace("%", "!%")
             .replace("_", "!_")
    )

    with get_connection() as conn:
        rows = conn.execute("""
            SELECT id, title, due_date, status
            FROM tasks
            WHERE status = 'pending'
            AND title LIKE ? ESCAPE '!'
            ORDER BY id DESC
        """, (f"%{escaped}%",)).fetchall()

        return [Task(**dict(row)) for row in rows]




def update_task(
    task_id: int,
    title: Optional[str] = None,
    due_date: Optional[str] = None
) -> bool:

    if title is None and due_date is None:
        return False

    updates, values = [], []

    if title is not None:
        title = title.strip()

        if not title:
            raise ValueError("Task title cannot be empty.")

        updates.append("title = ?")
        values.append(title)

    if due_date is not None:
        updates.append("due_date = ?")
        values.append(due_date)

    values.append(task_id)

    with get_connection() as conn:
        cursor = conn.execute(
            f"UPDATE tasks SET {', '.join(updates)} WHERE id = ? AND status = 'pending'",
            values
        )
        return cursor.rowcount > 0




def get_task(task_id: int) -> Optional[Task]:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT id, title, due_date, status FROM tasks WHERE id = ?",
            (task_id,)
        ).fetchone()

        return Task(**dict(row)) if row else None




def restore_task(task: dict) -> None:
    

    with get_connection() as conn:
        conn.execute("""
            INSERT INTO tasks (id, title, due_date, status)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                title = excluded.title,
                due_date = excluded.due_date,
                status = excluded.status
        """, (
            task["id"],
            task["title"],
            task["due_date"],
            task["status"]
        ))