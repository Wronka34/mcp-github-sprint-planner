import sqlite3
from pathlib import Path
from typing import Optional
from src.models import ProjectCreate, SprintCreate, TaskCreate, TaskStatus

DB_PATH = Path(__file__).resolve().parent.parent / "planner.db"


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row  
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db() -> None:
    """Tworzy tabele w bazie SQLite, jeśli jeszcze nie istnieją."""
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
                sprint_id INTEGER,
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                story_points INTEGER DEFAULT 3,
                priority TEXT DEFAULT 'MEDIUM',
                status TEXT DEFAULT 'TODO',
                github_issue_url TEXT,
                FOREIGN KEY (sprint_id) REFERENCES sprints(id) ON DELETE SET NULL
            );
        """)


def create_project(project: ProjectCreate) -> int:
    with get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO projects (name, description, repo_url) VALUES (?, ?, ?)",
            (project.name, project.description, project.repo_url),
        )
        return cursor.lastrowid


def create_sprint(sprint: SprintCreate) -> int:
    with get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO sprints (project_id, name, goal) VALUES (?, ?, ?)",
            (sprint.project_id, sprint.name, sprint.goal),
        )
        return cursor.lastrowid


def create_task(task: TaskCreate) -> int:
    with get_connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO tasks (sprint_id, title, description, story_points, priority)
            VALUES (?, ?, ?, ?, ?)
            """,
            (task.sprint_id, task.title, task.description, task.story_points, task.priority.value),
        )
        return cursor.lastrowid


def get_project_overview(project_id: int) -> dict:
    """Pobiera cały plan projektu wraz ze sprintami i przypisanymi zadaniami."""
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
