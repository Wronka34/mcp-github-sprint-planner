from contextlib import contextmanager
import sqlite3
from pathlib import Path
from typing import Iterator
from src.models import TaskStatus, ApprovedProjectPlan

DB_PATH = Path(__file__).resolve().parent.parent / "planner.db"


@contextmanager
def get_connection() -> Iterator[sqlite3.Connection]:
    """Zarządza transakcją atomową (commit/rollback) oraz gwarantuje zamknięcie połączenia."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    """Tworzy tabele w bazie SQLite wraz z ograniczeniami integralności (CHECK)."""
    with get_connection() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS projects (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                description TEXT NOT NULL,
                repo_url TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS sprints (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                goal TEXT NOT NULL,
                github_milestone_number INTEGER,
                FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
            );

             CREATE TABLE IF NOT EXISTS tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sprint_id INTEGER NOT NULL,
                epic TEXT NOT NULL DEFAULT 'Core',
                issue_type TEXT NOT NULL DEFAULT 'USER_STORY'
                    CHECK (issue_type IN ('USER_STORY', 'TASK', 'BUG', 'SPIKE', 'RISK')),
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                story_points INTEGER NOT NULL DEFAULT 3 CHECK (story_points IN (1, 2, 3, 5, 8)),
                priority TEXT NOT NULL DEFAULT 'MEDIUM' CHECK (priority IN ('LOW', 'MEDIUM', 'HIGH')),
                status TEXT NOT NULL DEFAULT 'TODO' CHECK (status IN ('BACKLOG', 'TODO', 'IN_PROGRESS', 'DONE')),
                github_issue_url TEXT,
                FOREIGN KEY (sprint_id) REFERENCES sprints(id) ON DELETE CASCADE
            );
        """)


def save_full_project_plan(plan: ApprovedProjectPlan) -> dict:
    """Zapisuje cały zatwierdzony projekt, sprinty i zadania w jednej atomowej transakcji."""
    with get_connection() as conn:
        project_cursor = conn.execute(
            "INSERT INTO projects (name, description, repo_url) VALUES (?, ?, ?)",
            (plan.name, plan.description, str(plan.repo_url) if plan.repo_url else None),
        )
        project_id = project_cursor.lastrowid

        sprints_count = 0
        tasks_count = 0
        total_sp = 0

        for sprint in plan.sprints:
            sprint_cursor = conn.execute(
                "INSERT INTO sprints (project_id, name, goal) VALUES (?, ?, ?)",
                (project_id, sprint.name, sprint.goal),
            )
            sprint_id = sprint_cursor.lastrowid
            sprints_count += 1

            for task in sprint.tasks:
                conn.execute(
                    """
                    INSERT INTO tasks (sprint_id, epic, issue_type, title, description, story_points, priority)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        sprint_id,
                        task.epic,
                        task.issue_type.value,
                        task.title,
                        task.description,
                        task.story_points,
                        task.priority.value,
                    ),
                )


                tasks_count += 1
                total_sp += task.story_points

        return {
            "project_id": project_id,
            "sprints_created": sprints_count,
            "tasks_created": tasks_count,
            "total_story_points": total_sp,
        }


def update_project_repo_url(project_id: int, repo_url: str) -> bool:
    """Zapisuje adres utworzonego repozytorium GitHub w lokalnym projekcie."""
    with get_connection() as conn:
        cursor = conn.execute(
            "UPDATE projects SET repo_url = ? WHERE id = ?",
            (repo_url, project_id),
        )
        return cursor.rowcount > 0


def set_sprint_milestone(sprint_id: int, milestone_number: int) -> bool:
    with get_connection() as conn:
        cursor = conn.execute(
            "UPDATE sprints SET github_milestone_number = ? WHERE id = ?",
            (milestone_number, sprint_id),
        )
        return cursor.rowcount > 0


def set_task_issue_url(task_id: int, issue_url: str) -> bool:
    with get_connection() as conn:
        cursor = conn.execute(
            "UPDATE tasks SET github_issue_url = ? WHERE id = ?",
            (issue_url, task_id),
        )
        return cursor.rowcount > 0

def get_project_overview(project_id: int) -> dict:
    with get_connection() as conn:
        project = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not project:
            return {"error": f"Nie znaleziono projektu o ID {project_id}"}

        sprints = conn.execute("SELECT * FROM sprints WHERE project_id = ?", (project_id,)).fetchall()
        result = dict(project)
        result["sprints"] = []

        for s in sprints:
            sprint_dict = dict(s)
            tasks = conn.execute("SELECT * FROM tasks WHERE sprint_id = ?", (s["id"],)).fetchall()
            sprint_dict["tasks"] = [dict(t) for t in tasks]
            sprint_dict["total_story_points"] = sum(t["story_points"] for t in tasks)
            result["sprints"].append(sprint_dict)

        return result


def update_task_status(task_id: int, status: TaskStatus) -> bool:
    with get_connection() as conn:
        cursor = conn.execute(
            "UPDATE tasks SET status = ? WHERE id = ?",
            (status.value, task_id),
        )
        return cursor.rowcount > 0
