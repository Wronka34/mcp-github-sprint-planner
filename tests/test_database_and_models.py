import sqlite3
from unittest.mock import patch
import pytest
from pydantic import ValidationError

from src import database as db
from src.models import (
    ApprovedProjectPlan,
    ApprovedSprintInput,
    ApprovedTaskInput,
    Priority,
    TaskStatus,
)


@pytest.fixture()
def temp_db(tmp_path, monkeypatch):
    """Podmienia ścieżkę bazy danych na tymczasowy plik dla każdego testu."""
    test_db_path = tmp_path / "test_planner.db"
    monkeypatch.setattr(db, "DB_PATH", test_db_path)
    db.init_db()
    return test_db_path


def _sample_plan() -> ApprovedProjectPlan:
    return ApprovedProjectPlan(
        name="  Habit Tracker  ",
        description="  Aplikacja do śledzenia nawyków  ",
        repo_url="https://github.com/user/habit-tracker",
        sprints=[
            ApprovedSprintInput(
                name="  Sprint 1  ",
                goal="  Fundamenty API  ",
                tasks=[
                    ApprovedTaskInput(
                        title="  Konfiguracja FastAPI  ",
                        epic="  Setup  ",
                        description="Jako dev chcę mieć endpoint /health.\n- [ ] Status 200",
                        story_points=3,
                        priority=Priority.HIGH,
                    ),
                    ApprovedTaskInput(
                        title="Autoryzacja JWT",
                        epic="Core Backend",
                        description="Jako użytkownik chcę się zalogować.\n- [ ] Token JWT",
                        story_points=5,
                        priority=Priority.MEDIUM,
                    ),
                ],
            )
        ],
    )


def test_models_validation_and_stripping():
    """Sprawdza czyszczenie spacji (mode='before'), strict=True oraz zbiór Fibonacciego."""
    plan = _sample_plan()
    assert plan.name == "Habit Tracker"
    assert plan.sprints[0].tasks[0].title == "Konfiguracja FastAPI"

    
    with pytest.raises(ValidationError):
        ApprovedTaskInput(
            title="     ",
            epic="Core",
            description="Poprawny opis zadania o odpowiedniej długości.",
            story_points=3,
        )

   
    with pytest.raises(ValidationError):
        ApprovedTaskInput(
            title="Nieprawidłowa estymacja",
            epic="Core",
            description="Poprawny opis zadania o odpowiedniej długości.",
            story_points=4,
        )


    with pytest.raises(ValidationError):
        ApprovedTaskInput(
            title="Błędny typ punktów",
            epic="Core",
            description="Poprawny opis zadania o odpowiedniej długości.",
            story_points="3",  
        )

    
    with pytest.raises(ValidationError):
        ApprovedProjectPlan(
            name="Projekt",
            description="Opis projektu testowego",
            sprints=[],
            unexpected_field="nielegalne_pole",  # type: ignore[call-arg]
        )


def test_save_full_project_plan_atomic_success(temp_db):
    """Sprawdza poprawny zapis projektu, sprintów, zadań oraz aktualizację statusów i linków."""
    plan = _sample_plan()
    summary = db.save_full_project_plan(plan)

    assert summary == {
        "project_id": 1,
        "sprints_created": 1,
        "tasks_created": 2,
        "total_story_points": 8,
    }

    overview = db.get_project_overview(1)
    assert overview["name"] == "Habit Tracker"
    assert overview["repo_url"] == "https://github.com/user/habit-tracker"
    assert len(overview["sprints"]) == 1
    assert overview["sprints"][0]["total_story_points"] == 8

    
    assert db.set_sprint_milestone(1, 10) is True
    assert db.set_sprint_milestone(999, 10) is False

    assert db.set_task_issue_url(1, "https://github.com/user/habit-tracker/issues/1") is True
    assert db.set_task_issue_url(999, "https://github.com/user/habit-tracker/issues/1") is False

    assert db.update_task_status(1, TaskStatus.DONE) is True
    assert db.update_task_status(999, TaskStatus.DONE) is False


def test_save_full_project_plan_rollback_on_failure(temp_db):
    """
    Weryfikuje atomowość transakcji: błąd przy zapisie drugiego zadania
    musi wycofać (ROLLBACK) cały projekt oraz pierwszy sprint.
    """
    plan = _sample_plan()

    # Wymuszamy naruszenie ograniczenia CHECK w SQLite dla drugiego zadania
    with db.get_connection() as conn:
        conn.execute(
            "INSERT INTO projects (name, description) VALUES ('Dummy', 'Dummy desc')"
        )

    original_connect = sqlite3.connect

    class FailingCursorWrapper:
        def __init__(self, real_conn):
            self._conn = real_conn
            self._task_inserts = 0

        def execute(self, sql, params=()):
            if "INSERT INTO tasks" in sql:
                self._task_inserts += 1
                if self._task_inserts == 2:
                    raise sqlite3.IntegrityError("Symulowany błąd przy drugim zadaniu")
            return self._conn.execute(sql, params)

        def __getattr__(self, name):
            return getattr(self._conn, name)

    def failing_connect(*args, **kwargs):
        return FailingCursorWrapper(original_connect(*args, **kwargs))

    with patch("sqlite3.connect", side_effect=failing_connect):
        with pytest.raises(sqlite3.IntegrityError):
            db.save_full_project_plan(plan)

    
    overview_nonexistent = db.get_project_overview(2)
    assert "error" in overview_nonexistent
