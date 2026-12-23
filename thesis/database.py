import sqlite3
from contextlib import contextmanager
from config import DB_PATH

@contextmanager
def get_connection():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db():
    with get_connection() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                due_date TEXT,
                status TEXT DEFAULT 'pending'
                CHECK(status IN ('pending', 'completed'))
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_input TEXT NOT NULL,
                detected_intent TEXT NOT NULL,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
                input_method TEXT,
                outcome TEXT
            )
        """)

        # Migrate existing databases without deleting stored data.
        columns = {
            row["name"]
            for row in conn.execute(
                "PRAGMA table_info(logs)"
            ).fetchall()
        }

        if "input_method" not in columns:
            conn.execute("""
                ALTER TABLE logs
                ADD COLUMN input_method TEXT
            """)

        if "outcome" not in columns:
            conn.execute("""
                ALTER TABLE logs
                ADD COLUMN outcome TEXT
            """)

    print("Database initialized successfully!")


if __name__ == "__main__":
    init_db()