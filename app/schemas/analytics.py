from datetime import datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator


class AnalyticsFilters(BaseModel):
    task_id: UUID | None
    start_at: datetime | None
    end_at: datetime | None


class ErrorBreakdown(BaseModel):
    error_category: str | None
    error_node_id: str | None
    count: int


class AnalyticsTotals(BaseModel):
    enrolled_students: int
    active_students: int
    total_tasks: int
    tasks_with_activity: int
    students_with_any_activity: int
    tasks_with_any_activity: int
    tutor_sessions: int
    question_count: int
    answer_count: int
    hint_count: int
    execution_runs: int
    execution_errors: int
    common_errors: list[ErrorBreakdown]
    average_time_to_solve_seconds: float | None


class TaskAnalytics(BaseModel):
    task_id: UUID
    title: str
    concept_tag: str | None
    active_students: int
    tutor_sessions: int
    question_count: int
    answer_count: int
    hint_count: int
    execution_runs: int
    execution_errors: int
    execution_metrics_available: bool
    common_errors: list[ErrorBreakdown]
    average_time_to_solve_seconds: float | None


class StudentTaskAnalytics(BaseModel):
    task_id: UUID
    title: str
    tutor_session_started: bool
    question_count: int
    answer_count: int
    hint_count: int
    execution_runs: int
    execution_errors: int
    execution_metrics_available: bool
    errors: list[ErrorBreakdown]
    time_to_solve_seconds: float | None
    teacher_grade: float | None
    teacher_feedback: str | None
    graded_at: datetime | None


class StudentAnalytics(BaseModel):
    student_id: UUID
    full_name: str
    tasks_with_tutor_activity: int
    tutor_sessions: int
    question_count: int
    answer_count: int
    hint_count: int
    execution_runs: int
    execution_errors: int
    execution_metrics_available: bool
    average_time_to_solve_seconds: float | None
    common_errors: list[ErrorBreakdown]
    tasks: list[StudentTaskAnalytics]


class TeacherGradeRequest(BaseModel):
    grade: Decimal = Field(ge=0, le=10, max_digits=3, decimal_places=1)
    feedback: str | None = Field(default=None, max_length=2000)

    @field_validator("feedback")
    @classmethod
    def normalize_feedback(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip() or None


class TeacherGradeResponse(BaseModel):
    class_id: UUID
    task_id: UUID
    student_id: UUID
    grade: float
    feedback: str | None
    graded_by: UUID | None
    graded_at: datetime


class ClassInsightResponse(BaseModel):
    status: Literal[
        "available", "insufficient_data", "not_configured", "generation_failed"
    ]
    refresh_status: Literal[
        "generated",
        "cached",
        "below_threshold",
        "not_configured",
        "generation_failed",
        "filtered",
    ]
    objective_summary: str | None
    detected_patterns: list[dict[str, Any]] = Field(default_factory=list)
    recommendations: list[str] = Field(default_factory=list)
    analyzed_events_count: int
    created_at: datetime | None


class ClassAnalyticsResponse(BaseModel):
    class_id: UUID
    filters: AnalyticsFilters
    totals: AnalyticsTotals
    tasks: list[TaskAnalytics]
    students: list[StudentAnalytics]
    insight: ClassInsightResponse
    execution_metrics_available: bool
    duration_metrics_available: bool
    unavailable_metrics: list[str] = Field(default_factory=list)