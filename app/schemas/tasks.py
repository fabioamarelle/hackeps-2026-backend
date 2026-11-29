import json
from datetime import datetime
from math import isfinite
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


def _validate_text(value: str, field_name: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError(f"{field_name} cannot be blank")
    return value


def _validate_graph_size(value: dict[str, Any] | None) -> dict[str, Any] | None:
    if value is not None and len(json.dumps(value, ensure_ascii=False, default=str)) > 20000:
        raise ValueError("Graph snapshot must not exceed 20 KB")
    return value


def _validate_student_graph(value: dict[str, Any]) -> dict[str, Any]:
    _validate_graph_size(value)
    nodes = value.get("nodes")
    if not isinstance(nodes, list) or not nodes:
        raise ValueError("Graph snapshot must contain at least one student-created node")
    return value


class CreateTaskRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=12000)
    theory: str = Field(min_length=1, max_length=12000)
    concept_tag: str | None = Field(default=None, max_length=80)
    starter_graph: dict[str, Any] = Field(
        default_factory=lambda: {"nodes": [], "edges": []}
    )
    reference_graph: dict[str, Any] | None = None
    test_cases: list[dict[str, Any]] = Field(default_factory=list, max_length=50)
    due_date: datetime | None = None

    @field_validator("title")
    @classmethod
    def strip_title(cls, value: str) -> str:
        return _validate_text(value, "Title")

    @field_validator("description")
    @classmethod
    def strip_description(cls, value: str) -> str:
        return _validate_text(value, "Description")

    @field_validator("theory")
    @classmethod
    def strip_theory(cls, value: str) -> str:
        return _validate_text(value, "Theory")

    @field_validator("concept_tag")
    @classmethod
    def strip_concept_tag(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip() or None

    @field_validator("starter_graph", "reference_graph")
    @classmethod
    def limit_graphs(
        cls, value: dict[str, Any] | None
    ) -> dict[str, Any] | None:
        return _validate_graph_size(value)

    @field_validator("starter_graph")
    @classmethod
    def validate_initial_nodes(cls, value: dict[str, Any]) -> dict[str, Any]:
        nodes = value.get("nodes", [])
        if not isinstance(nodes, list):
            raise ValueError("Starter graph nodes must be an array")
        for node in nodes:
            if not isinstance(node, dict):
                raise ValueError("Each starter graph node must be an object")
            for coordinate in ("x", "y"):
                coordinate_value = node.get(coordinate)
                if coordinate_value is not None and (
                    isinstance(coordinate_value, bool)
                    or not isinstance(coordinate_value, (int, float))
                    or not isfinite(coordinate_value)
                ):
                    raise ValueError(f"Node {coordinate} position must be a finite number")
        return value

    @field_validator("test_cases")
    @classmethod
    def limit_test_case_size(
        cls, value: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        if len(json.dumps(value, ensure_ascii=False, default=str)) > 20000:
            raise ValueError("Test cases must not exceed 20 KB")
        return value

    @field_validator("due_date")
    @classmethod
    def require_timezone(cls, value: datetime | None) -> datetime | None:
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("Due date must include a timezone")
        return value


class TaskResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    class_id: UUID
    title: str
    description: str
    theory: str
    concept_tag: str | None
    starter_graph: dict[str, Any]
    test_cases: list[dict[str, Any]] = Field(default_factory=list)
    due_date: datetime | None
    created_at: datetime
    student_status: str | None = None
    student_grade: float | None = None
    student_feedback: str | None = None


class HintQuestionRequest(BaseModel):
    graph_snapshot: dict[str, Any]
    error_context: str | None = Field(default=None, max_length=3000)

    @field_validator("graph_snapshot")
    @classmethod
    def validate_graph_snapshot(cls, value: dict[str, Any]) -> dict[str, Any]:
        return _validate_student_graph(value)


class HintAnswerRequest(BaseModel):
    answer: str = Field(min_length=1, max_length=3000)
    graph_snapshot: dict[str, Any]
    error_context: str | None = Field(default=None, max_length=3000)

    @field_validator("answer")
    @classmethod
    def strip_answer(cls, value: str) -> str:
        return _validate_text(value, "Answer")

    @field_validator("graph_snapshot")
    @classmethod
    def validate_graph_snapshot(cls, value: dict[str, Any]) -> dict[str, Any]:
        return _validate_student_graph(value)


class TutorMessageResponse(BaseModel):
    role: Literal["ai", "student"]
    type: Literal["question", "answer", "hint"]
    content: str
    timestamp: datetime


class HintQuestionResponse(BaseModel):
    question: str
    hint_count: int


class HintResponse(BaseModel):
    hint: str
    hint_count: int


class RecordExecutionRequest(BaseModel):
    event_type: Literal["RUN_SUCCESS", "RUN_ERROR"]
    error_category: str | None = Field(default=None, max_length=50)
    error_node_id: str | None = Field(default=None, max_length=100)
    error_detail: str | None = Field(default=None, max_length=2000)
    graph_snapshot: dict[str, Any] | None = None


class RecordExecutionResponse(BaseModel):
    recorded: bool
    event_type: str


class SaveDraftRequest(BaseModel):
    graph: dict[str, Any]
    status: Literal["in_progress", "solved"] | None = None


class StudentDraftResponse(BaseModel):
    graph: dict[str, Any]
    status: str
    hints_used_count: int
    attempts_count: int
    started_at: datetime | None
    solved_at: datetime | None
    teacher_grade: float | None = None
    teacher_feedback: str | None = None


class TutorSessionResponse(BaseModel):
    messages: list[TutorMessageResponse]
    hint_count: int