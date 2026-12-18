from enum import Enum
from typing import Any, Optional
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator

ALLOWED_STORY_POINTS = {1, 2, 3, 5, 8}

class IssueType(str, Enum):
    USER_STORY = "USER_STORY"
    TASK = "TASK"
    BUG = "BUG"
    SPIKE = "SPIKE"
    RISK = "RISK"

class TaskStatus(str, Enum):
    BACKLOG = "BACKLOG"
    TODO = "TODO"
    IN_PROGRESS = "IN_PROGRESS"
    DONE = "DONE"


class Priority(str, Enum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


class ApprovedTaskInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(..., min_length=3, description="Tytuł zadania")
    epic: str = Field(..., min_length=2, description="Nazwa Epika")
    issue_type: IssueType = Field(
        default=IssueType.USER_STORY,
        description="Typ zgłoszenia: USER_STORY, TASK, BUG, SPIKE lub RISK",
    )
    description: str = Field(..., min_length=10, description="Opis zadania oraz Kryteria Akceptacji w Markdownie")
    story_points: int = Field(default=3, strict=True, description="Estymacja w ciągu Fibonacciego: 1, 2, 3, 5 lub 8")
    priority: Priority = Field(default=Priority.MEDIUM, description="Priorytet zadania")

    @field_validator("title", "epic", "description", mode="before")
    @classmethod
    def strip_whitespace(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip()
        return value

    @field_validator("story_points")
    @classmethod
    def validate_fibonacci_sp(cls, v: int) -> int:
        if v not in ALLOWED_STORY_POINTS:
            raise ValueError(f"Story Points muszą należeć do zbioru {sorted(ALLOWED_STORY_POINTS)}, otrzymano: {v}")
        return v


class ApprovedSprintInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=3, description="Nazwa sprintu, np. 'Sprint 1: Fundamenty i API'")
    goal: str = Field(..., min_length=5, description="Cel biznesowy/techniczny sprintu")
    tasks: list[ApprovedTaskInput] = Field(..., min_length=1, description="Lista zadań przypisanych do tego sprintu")

    @field_validator("name", "goal", mode="before")
    @classmethod
    def strip_whitespace(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip()
        return value


class ApprovedProjectPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=2, description="Nazwa projektu")
    description: str = Field(..., min_length=5, description="Krótki opis założeń projektu")
    repo_url: Optional[HttpUrl] = Field(default=None, description="Opcjonalny link do repozytorium GitHub")
    sprints: list[ApprovedSprintInput] = Field(..., min_length=1, description="Lista zaplanowanych sprintów")

    @field_validator("name", "description", mode="before")
    @classmethod
    def strip_whitespace(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip()
        return value
