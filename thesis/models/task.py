from dataclasses import dataclass
from typing import Optional, Literal


@dataclass
class Task:
    id: int
    title: str
    due_date: Optional[str] = None
    status: Literal["pending", "completed"] = "pending"