from enum import Enum
from typing import Optional
from pydantic import BaseModel, Field


class TaskStatus(str, Enum):
    BACKLOG = "BACKLOG"
    TODO = "TODO"
    IN_PROGRESS = "IN_PROGRESS"
    DONE = "DONE"


class Priority(str, Enum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


class TaskCreate(BaseModel):
    title: str = Field(..., min_length=3, description="Krótki, konkretny tytuł zadania")
    description: str = Field(..., description="Opis zadania wraz z kryteriami akceptacji (Acceptance Criteria)")
    story_points: int = Field(default=3, ge=1, le=13, description="Estymacja trudności w ciągu Fibonacciego (1, 2, 3, 5, 8, 13)")
    priority: Priority = Field(default=Priority.MEDIUM, description="Priorytet zadania")
    sprint_id: Optional[int] = Field(default=None, description="ID sprintu, do którego przypisane jest zadanie")


class SprintCreate(BaseModel):
    project_id: int
    name: str = Field(..., description="Nazwa sprintu, np. 'Sprint 1: Konfiguracja i MVP'")
    goal: str = Field(..., description="Główny cel biznesowy/techniczny sprintu")


class ProjectCreate(BaseModel):
    name: str = Field(..., description="Nazwa projektu")
    description: str = Field(..., description="Krótki opis założeń projektu")
    repo_url: Optional[str] = Field(default=None, description="Link do repozytorium na GitHubie")
