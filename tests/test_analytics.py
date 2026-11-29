import json
import re
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy.dialects import postgresql

from app.models import (
    Class,
    ClassAdmin,
    ClassAIInsight,
    ClassEnrollment,
    StudentTaskProgress,
    Task,
    User,
)
from app.routes.analytics import get_class_analytics, set_student_task_grade
from app.schemas.analytics import ClassAnalyticsResponse, TeacherGradeRequest
from app.services.class_analytics import build_class_analytics


class FakeResult:
    def __init__(self, rows: list[object]) -> None:
        self.rows = rows

    def all(self) -> list[object]:
        return self.rows

    def scalars(self) -> "FakeResult":
        return self


class FakeSession:
    def __init__(
        self,
        scalar_results: list[object | None],
        execute_results: list[list[object]] | None = None,
    ) -> None:
        self.scalar_results = iter(scalar_results)
        self.execute_results = iter(execute_results or [])
        self.statements: list[object] = []
        self.added: list[object] = []
        self.commits = 0
        self.rollbacks = 0

    async def scalar(self, statement: object) -> object | None:
        return next(self.scalar_results)

    async def execute(self, statement: object) -> FakeResult:
        statement.compile(dialect=postgresql.dialect())  # type: ignore[attr-defined]
        self.statements.append(statement)
        return FakeResult(next(self.execute_results))

    def add(self, instance: object) -> None:
        self.added.append(instance)

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        self.rollbacks += 1

    async def refresh(self, instance: object) -> None:
        if isinstance(instance, ClassAIInsight):
            instance.id = instance.id or uuid4()
            instance.created_at = instance.created_at or datetime.now(timezone.utc)


class FakeChatCompletions:
    def __init__(self, content: str, error: Exception | None = None) -> None:
        self.content = content
        self.error = error
        self.calls: list[dict[str, object]] = []

    async def create(self, **kwargs: object) -> object:
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=self.content))]
        )


def make_request(
    openai_client: object | None = None, **settings: object
) -> SimpleNamespace:
    state = {
        "openai_client": openai_client,
        "openai_model": "gpt-4o-mini",
        "analytics_min_events": 12,
        "analytics_min_active_students": 3,
        "analytics_min_new_events": 8,
    }
    state.update(settings)
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(**state)))


def make_openai_client(
    content: str, error: Exception | None = None
) -> tuple[SimpleNamespace, FakeChatCompletions]:
    completions = FakeChatCompletions(content, error)
    client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    return client, completions


def make_tutor_activity_session(
    teacher: User,
    classroom: Class,
    *,
    latest_insight: ClassAIInsight | None = None,
    cycles: int = 1,
) -> tuple[FakeSession, list[object]]:
    task_id = uuid4()
    task = SimpleNamespace(id=task_id, title="Loops", concept_tag="loops")
    students = [
        (uuid4(), "Student One"),
        (uuid4(), "Student Two"),
        (uuid4(), "Student Three"),
    ]
    roster_rows = [
        SimpleNamespace(student_id=student_id, full_name=name)
        for student_id, name in students
    ]
    tutor_sessions = []
    for student_id, _ in students:
        messages = []
        for cycle in range(cycles):
            messages.extend(
                [
                    {
                        "role": "ai",
                        "type": "question",
                        "timestamp": f"2026-11-01T0{cycle}:00:00Z",
                    },
                    {
                        "role": "student",
                        "type": "answer",
                        "timestamp": f"2026-11-01T0{cycle}:01:00Z",
                    },
                    {
                        "role": "ai",
                        "type": "hint",
                        "timestamp": f"2026-11-01T0{cycle}:02:00Z",
                    },
                ]
            )
        tutor_sessions.append(
            SimpleNamespace(
                student_id=student_id,
                task_id=task_id,
                current_hint_level=cycles,
                messages=messages,
            )
        )
    session = FakeSession(
        [
            teacher,
            classroom,
            ClassAdmin(class_id=classroom.id, teacher_id=teacher.id),
            latest_insight,
        ],
        [
            roster_rows,
            [task],
            tutor_sessions,
            [],
            [],
        ],
    )
    return session, [student_id for student_id, _ in students]


def make_saved_insight(class_id: object, analyzed_events_count: int) -> ClassAIInsight:
    return ClassAIInsight(
        class_id=class_id,
        task_id=None,
        detected_patterns=[
            {"kind": "recommendation", "pattern": "Review the loop concept."}
        ],
        objective_summary="The class is using the tutor to reflect on loops.",
        analyzed_events_count=analyzed_events_count,
        created_at=datetime(2026, 11, 1, tzinfo=timezone.utc),
    )


def test_class_ai_insight_model_supports_class_wide_snapshot() -> None:
    assert ClassAIInsight.__table__.c.task_id.nullable is True


def test_analytics_route_is_registered_in_application() -> None:
    from app.config import Settings
    from app.main import create_app

    app = create_app(
        Settings(
            _env_file=None,
            database_url="postgresql://user:password@db.example/tsdb",
            jwt_secret_key="unit-test-signing-secret-that-is-long-enough",
        )
    )

    operation = app.openapi()["paths"]["/classes/{class_id}/analytics"]["get"]
    assert {parameter["name"] for parameter in operation["parameters"]} == {
        "class_id",
        "task_id",
        "start_at",
        "end_at",
    }
    assert "200" in operation["responses"]
    assert (
        "/classes/{class_id}/tasks/{task_id}/students/{student_id}/grade"
        in app.openapi()["paths"]
    )


def test_frontend_analytics_example_matches_response_contract() -> None:
    documentation = Path("FRONTEND.md").read_text(encoding="utf-8")
    example = re.search(
        r"### `GET /classes/\{class_id\}/analytics`.*?```json\s*(.*?)\s*```",
        documentation,
        re.DOTALL,
    )

    assert example is not None
    payload = json.loads(example.group(1))
    ClassAnalyticsResponse.model_validate(payload)


def make_user(role: str) -> User:
    return User(
        id=uuid4(),
        email="user@example.com",
        full_name="Test User",
        password_hash=None,
        role=role,
    )


def make_message(
    student_id: object,
    task_id: object,
    role: str,
    message_type: str,
    timestamp: str | None,
) -> SimpleNamespace:
    return SimpleNamespace(
        student_id=student_id,
        task_id=task_id,
        message_role=role,
        message_type=message_type,
        message_timestamp=timestamp,
    )


def test_class_analytics_includes_enrolled_students_without_tutor_activity() -> None:
    class_id = uuid4()
    active_student_id = uuid4()
    inactive_student_id = uuid4()
    first_task_id = uuid4()
    second_task_id = uuid4()
    tasks = [
        SimpleNamespace(id=first_task_id, title="Loops"),
        SimpleNamespace(id=second_task_id, title="Conditions"),
    ]
    report = build_class_analytics(
        class_id=class_id,
        roster=[(active_student_id, "Ada"), (inactive_student_id, "Grace")],
        tasks=tasks,
        sessions=[
            SimpleNamespace(
                student_id=active_student_id,
                task_id=first_task_id,
                current_hint_level=2,
            )
        ],
        message_events=[
            make_message(active_student_id, first_task_id, "ai", "question", None),
            make_message(active_student_id, first_task_id, "student", "answer", None),
            make_message(active_student_id, first_task_id, "ai", "hint", None),
            make_message(active_student_id, first_task_id, "ai", "hint", None),
        ],
        start_at=None,
        end_at=None,
    )

    assert report["totals"] == {
        "enrolled_students": 2,
        "active_students": 1,
        "total_tasks": 2,
        "tasks_with_activity": 1,
        "students_with_any_activity": 1,
        "tasks_with_any_activity": 1,
        "tutor_sessions": 1,
        "question_count": 1,
        "answer_count": 1,
        "hint_count": 2,
        "execution_runs": 0,
        "execution_errors": 0,
        "common_errors": [],
        "average_time_to_solve_seconds": None,
    }
    assert len(report["students"]) == 2
    inactive_student = next(
        row for row in report["students"] if row["student_id"] == inactive_student_id
    )
    assert inactive_student["question_count"] == 0
    assert inactive_student["hint_count"] == 0
    assert len(inactive_student["tasks"]) == 2
    assert report["tasks"][1]["active_students"] == 0
    assert report["execution_metrics_available"] is False
    assert report["duration_metrics_available"] is False
    assert report["unavailable_metrics"] == [
        "execution_runs",
        "execution_errors",
        "time_to_solve",
    ]


def test_execution_errors_duration_and_manual_grade_are_aggregated() -> None:
    first_student_id = uuid4()
    second_student_id = uuid4()
    task_id = uuid4()
    started_at = datetime(2026, 11, 1, 9, tzinfo=timezone.utc)
    solved_at = datetime(2026, 11, 1, 9, 5, tzinfo=timezone.utc)
    task = SimpleNamespace(id=task_id, title="Loops", concept_tag="loops")
    errors = [
        SimpleNamespace(
            student_id=first_student_id,
            task_id=task_id,
            event_type="RUN_ERROR",
            error_category="WRONG_CONDITION",
            error_node_id="condition-1",
            created_at=started_at,
        ),
        SimpleNamespace(
            student_id=first_student_id,
            task_id=task_id,
            event_type="RUN_SUCCESS",
            error_category=None,
            error_node_id=None,
            created_at=solved_at,
        ),
        SimpleNamespace(
            student_id=second_student_id,
            task_id=task_id,
            event_type="RUN_ERROR",
            error_category="WRONG_CONDITION",
            error_node_id="condition-1",
            created_at=solved_at,
        ),
    ]
    progress = [
        SimpleNamespace(
            student_id=first_student_id,
            task_id=task_id,
            started_at=started_at,
            solved_at=solved_at,
            teacher_grade=Decimal("8.5"),
            teacher_feedback="Good reasoning",
            graded_at=solved_at,
        ),
        SimpleNamespace(
            student_id=second_student_id,
            task_id=task_id,
            started_at=started_at,
            solved_at=None,
            teacher_grade=None,
            teacher_feedback=None,
            graded_at=None,
        ),
    ]

    report = build_class_analytics(
        class_id=uuid4(),
        roster=[(first_student_id, "Ada"), (second_student_id, "Grace")],
        tasks=[task],
        sessions=[],
        message_events=[],
        start_at=None,
        end_at=None,
        execution_events=errors,
        progress_records=progress,
    )

    assert report["totals"]["execution_runs"] == 3
    assert report["totals"]["execution_errors"] == 2
    assert report["totals"]["common_errors"] == [
        {
            "error_category": "WRONG_CONDITION",
            "error_node_id": "condition-1",
            "count": 2,
        }
    ]
    assert report["totals"]["average_time_to_solve_seconds"] == 300.0
    first_row = next(
        row for row in report["students"] if row["student_id"] == first_student_id
    )
    assert first_row["execution_errors"] == 1
    assert first_row["tasks"][0]["teacher_grade"] == Decimal("8.5")
    assert first_row["tasks"][0]["time_to_solve_seconds"] == 300.0
    assert report["execution_metrics_available"] is True
    assert report["duration_metrics_available"] is True


def test_period_uses_timestamped_messages_with_inclusive_start_and_exclusive_end() -> None:
    student_id = uuid4()
    task_id = uuid4()
    start_at = datetime(2026, 11, 1, tzinfo=timezone.utc)
    end_at = datetime(2026, 11, 2, tzinfo=timezone.utc)
    report = build_class_analytics(
        class_id=uuid4(),
        roster=[(student_id, "Ada")],
        tasks=[SimpleNamespace(id=task_id, title="Loops")],
        sessions=[
            SimpleNamespace(student_id=student_id, task_id=task_id, current_hint_level=3)
        ],
        message_events=[
            make_message(student_id, task_id, "ai", "question", "2026-10-31T23:59:59Z"),
            make_message(student_id, task_id, "ai", "question", "2026-11-01T00:00:00Z"),
            make_message(student_id, task_id, "student", "answer", "2026-11-01T12:00:00Z"),
            make_message(student_id, task_id, "ai", "hint", "2026-11-02T00:00:00Z"),
        ],
        start_at=start_at,
        end_at=end_at,
    )

    assert report["totals"]["question_count"] == 1
    assert report["totals"]["answer_count"] == 1
    assert report["totals"]["hint_count"] == 0
    assert report["totals"]["active_students"] == 1


def test_unrecognized_messages_and_missing_timestamps_are_not_period_activity() -> None:
    student_id = uuid4()
    task_id = uuid4()
    session_summary = SimpleNamespace(
        student_id=student_id, task_id=task_id, current_hint_level=1
    )
    events = [
        make_message(student_id, task_id, "student", "question", None),
        make_message(student_id, task_id, "ai", "hint", "not-a-date"),
    ]

    all_time = build_class_analytics(
        class_id=uuid4(),
        roster=[(student_id, "Ada")],
        tasks=[SimpleNamespace(id=task_id, title="Loops")],
        sessions=[session_summary],
        message_events=events,
        start_at=None,
        end_at=None,
    )
    filtered = build_class_analytics(
        class_id=uuid4(),
        roster=[(student_id, "Ada")],
        tasks=[SimpleNamespace(id=task_id, title="Loops")],
        sessions=[session_summary],
        message_events=events,
        start_at=datetime(2026, 11, 1, tzinfo=timezone.utc),
        end_at=None,
    )

    assert all_time["totals"]["hint_count"] == 1
    assert all_time["totals"]["question_count"] == 0
    assert filtered["totals"]["active_students"] == 0
    assert filtered["totals"]["hint_count"] == 0


@pytest.mark.asyncio
async def test_class_admin_can_query_analytics_and_filters_are_returned() -> None:
    teacher = make_user("teacher")
    classroom = Class(
        id=uuid4(), teacher_id=teacher.id, name="Biology", join_code="AB12CD34"
    )
    student_id = uuid4()
    task_id = uuid4()
    start_at = datetime(2026, 11, 1, tzinfo=timezone.utc)
    end_at = datetime(2026, 11, 2, tzinfo=timezone.utc)
    session = FakeSession(
        [
            teacher,
            classroom,
            ClassAdmin(class_id=classroom.id, teacher_id=teacher.id),
            None,
        ],
        [
            [SimpleNamespace(student_id=student_id, full_name="Ada")],
            [SimpleNamespace(id=task_id, title="Loops", concept_tag=None)],
            [
                SimpleNamespace(
                    student_id=student_id,
                    task_id=task_id,
                    current_hint_level=1,
                    messages=[
                        {
                            "role": "ai",
                            "type": "hint",
                            "timestamp": "2026-11-01T12:00:00Z",
                        }
                    ],
                )
            ],
            [],
            [],
        ],
    )

    response = await get_class_analytics(
        class_id=classroom.id,
        request=make_request(),
        task_id=task_id,
        start_at=start_at,
        end_at=end_at,
        claims={"sub": str(teacher.id)},
        session=session,  # type: ignore[arg-type]
    )

    assert response.filters.task_id == task_id
    assert response.filters.start_at == start_at
    assert response.totals.hint_count == 1
    assert response.students[0].full_name == "Ada"
    assert response.execution_metrics_available is False
    assert response.duration_metrics_available is False


@pytest.mark.asyncio
async def test_class_analytics_handles_tutor_sessions_with_no_messages() -> None:
    teacher = make_user("teacher")
    classroom = Class(
        id=uuid4(), teacher_id=teacher.id, name="Biology", join_code="AB12CD34"
    )
    student_id = uuid4()
    task_id = uuid4()
    session = FakeSession(
        [
            teacher,
            classroom,
            ClassAdmin(class_id=classroom.id, teacher_id=teacher.id),
            None,
        ],
        [
            [SimpleNamespace(student_id=student_id, full_name="Ada")],
            [SimpleNamespace(id=task_id, title="Loops", concept_tag=None)],
            [
                SimpleNamespace(
                    student_id=student_id,
                    task_id=task_id,
                    current_hint_level=0,
                    messages=[],
                )
            ],
            [],
            [],
        ],
    )

    response = await get_class_analytics(
        class_id=classroom.id,
        request=make_request(),
        claims={"sub": str(teacher.id)},
        session=session,  # type: ignore[arg-type]
    )

    assert response.totals.question_count == 0
    assert response.totals.answer_count == 0
    assert response.totals.hint_count == 0
    assert response.students[0].tasks_with_tutor_activity == 1
    assert response.students[0].tutor_sessions == 1
    compiled_statements = [
        str(statement.compile(dialect=postgresql.dialect()))
        for statement in session.statements
    ]
    tasks_query = next(sql for sql in compiled_statements if "FROM tasks" in sql)
    sessions_query = next(
        sql for sql in compiled_statements if "FROM student_ai_sessions" in sql
    )
    events_query = next(sql for sql in compiled_statements if "FROM task_events" in sql)
    progress_query = next(
        sql for sql in compiled_statements if "FROM student_task_progress" in sql
    )
    assert "reference_graph" not in tasks_query
    assert "test_cases" not in tasks_query
    assert "diagnosed_misconception" not in sessions_query
    assert "graph_snapshot" not in events_query
    assert "error_detail" not in events_query
    assert "current_graph" not in progress_query


@pytest.mark.asyncio
async def test_only_class_admin_can_query_analytics() -> None:
    teacher = make_user("teacher")
    classroom = Class(
        id=uuid4(), teacher_id=teacher.id, name="Biology", join_code="AB12CD34"
    )
    session = FakeSession([teacher, classroom, None])

    with pytest.raises(HTTPException) as error:
        await get_class_analytics(
            class_id=classroom.id,
            request=make_request(),
            task_id=None,
            start_at=None,
            end_at=None,
            claims={"sub": str(teacher.id)},
            session=session,  # type: ignore[arg-type]
        )

    assert error.value.status_code == 403


@pytest.mark.asyncio
async def test_student_cannot_query_class_analytics() -> None:
    student = make_user("student")
    session = FakeSession([student])

    with pytest.raises(HTTPException) as error:
        await get_class_analytics(
            class_id=uuid4(),
            request=make_request(),
            task_id=None,
            start_at=None,
            end_at=None,
            claims={"sub": str(student.id)},
            session=session,  # type: ignore[arg-type]
        )

    assert error.value.status_code == 403


@pytest.mark.asyncio
async def test_period_must_be_timezone_aware_and_non_empty() -> None:
    teacher = make_user("teacher")

    with pytest.raises(HTTPException) as error:
        await get_class_analytics(
            class_id=uuid4(),
            request=make_request(),
            task_id=None,
            start_at=datetime(2026, 11, 1),
            end_at=None,
            claims={"sub": str(teacher.id)},
            session=FakeSession([]),  # type: ignore[arg-type]
        )

    assert error.value.status_code == 422


@pytest.mark.asyncio
async def test_period_end_must_be_later_than_start() -> None:
    teacher = make_user("teacher")

    with pytest.raises(HTTPException) as error:
        await get_class_analytics(
            class_id=uuid4(),
            request=make_request(),
            task_id=None,
            start_at=datetime(2026, 11, 2, tzinfo=timezone.utc),
            end_at=datetime(2026, 11, 1, tzinfo=timezone.utc),
            claims={"sub": str(teacher.id)},
            session=FakeSession([]),  # type: ignore[arg-type]
        )

    assert error.value.status_code == 422


@pytest.mark.asyncio
async def test_ai_recommendation_uses_only_anonymous_aggregates_and_persists_snapshot() -> None:
    teacher = make_user("teacher")
    classroom = Class(
        id=uuid4(), teacher_id=teacher.id, name="Biology", join_code="AB12CD34"
    )
    client, completions = make_openai_client(
        json.dumps(
            {
                "objective_summary": "Students are using guided reflection while studying loops.",
                "recommendations": [
                    "Revisit how repetition supports a task goal."
                ],
            }
        )
    )
    session, student_ids = make_tutor_activity_session(teacher, classroom)
    request = make_request(
        client,
        analytics_min_events=9,
        analytics_min_active_students=3,
        analytics_min_new_events=3,
    )

    response = await get_class_analytics(
        class_id=classroom.id,
        request=request,
        claims={"sub": str(teacher.id)},
        session=session,  # type: ignore[arg-type]
    )

    assert response.insight.status == "available"
    assert response.insight.refresh_status == "generated"
    assert response.insight.recommendations == [
        "Revisit how repetition supports a task goal."
    ]
    assert response.insight.analyzed_events_count == 9
    assert response.totals.question_count == 3
    assert response.totals.answer_count == 3
    assert response.totals.hint_count == 3
    assert session.commits == 1
    assert isinstance(session.added[0], ClassAIInsight)
    assert session.added[0].task_id is None

    context = json.loads(completions.calls[0]["messages"][1]["content"])
    assert context["active_students"] == 3
    assert context["tasks"][0]["concept_tag"] == "loops"
    for private_value in [
        teacher.email,
        teacher.full_name,
        str(classroom.id),
        *(str(student_id) for student_id in student_ids),
        "Student One",
        "Student Two",
        "Student Three",
    ]:
        assert private_value not in json.dumps(context)
    assert completions.calls[0]["response_format"] == {"type": "json_object"}


@pytest.mark.asyncio
async def test_cached_insight_is_reused_until_enough_new_activity() -> None:
    teacher = make_user("teacher")
    classroom = Class(
        id=uuid4(), teacher_id=teacher.id, name="Biology", join_code="AB12CD34"
    )
    latest = make_saved_insight(classroom.id, analyzed_events_count=9)
    session, _ = make_tutor_activity_session(
        teacher, classroom, latest_insight=latest
    )

    response = await get_class_analytics(
        class_id=classroom.id,
        request=make_request(
            analytics_min_events=1,
            analytics_min_active_students=1,
            analytics_min_new_events=3,
        ),
        claims={"sub": str(teacher.id)},
        session=session,  # type: ignore[arg-type]
    )

    assert response.insight.status == "available"
    assert response.insight.refresh_status == "cached"
    assert response.insight.objective_summary == latest.objective_summary
    assert response.insight.recommendations == ["Review the loop concept."]
    assert session.commits == 0


@pytest.mark.asyncio
async def test_ai_failure_returns_previous_insight_and_keeps_statistics() -> None:
    teacher = make_user("teacher")
    classroom = Class(
        id=uuid4(), teacher_id=teacher.id, name="Biology", join_code="AB12CD34"
    )
    latest = make_saved_insight(classroom.id, analyzed_events_count=9)
    client, completions = make_openai_client("", RuntimeError("service unavailable"))
    session, _ = make_tutor_activity_session(
        teacher, classroom, latest_insight=latest, cycles=2
    )

    response = await get_class_analytics(
        class_id=classroom.id,
        request=make_request(client),
        claims={"sub": str(teacher.id)},
        session=session,  # type: ignore[arg-type]
    )

    assert response.insight.status == "available"
    assert response.insight.refresh_status == "generation_failed"
    assert response.insight.objective_summary == latest.objective_summary
    assert response.totals.question_count == 6
    assert response.totals.hint_count == 6
    assert len(completions.calls) == 1
    assert session.commits == 0


@pytest.mark.asyncio
async def test_missing_openai_client_does_not_block_class_statistics() -> None:
    teacher = make_user("teacher")
    classroom = Class(
        id=uuid4(), teacher_id=teacher.id, name="Biology", join_code="AB12CD34"
    )
    session, _ = make_tutor_activity_session(teacher, classroom)

    response = await get_class_analytics(
        class_id=classroom.id,
        request=make_request(
            analytics_min_events=9,
            analytics_min_active_students=3,
            analytics_min_new_events=3,
        ),
        claims={"sub": str(teacher.id)},
        session=session,  # type: ignore[arg-type]
    )

    assert response.insight.status == "not_configured"
    assert response.insight.refresh_status == "not_configured"
    assert response.totals.active_students == 3
    assert response.totals.question_count == 3
    assert session.commits == 0


@pytest.mark.asyncio
async def test_ai_generation_waits_until_event_threshold_is_met() -> None:
    teacher = make_user("teacher")
    classroom = Class(
        id=uuid4(), teacher_id=teacher.id, name="Biology", join_code="AB12CD34"
    )
    client, completions = make_openai_client(
        json.dumps(
            {
                "objective_summary": "Students are beginning to engage with the tutor.",
                "recommendations": ["Keep exploring the current topic."],
            }
        )
    )
    session, _ = make_tutor_activity_session(teacher, classroom)

    response = await get_class_analytics(
        class_id=classroom.id,
        request=make_request(
            client,
            analytics_min_events=10,
            analytics_min_active_students=3,
            analytics_min_new_events=3,
        ),
        claims={"sub": str(teacher.id)},
        session=session,  # type: ignore[arg-type]
    )

    assert response.insight.status == "insufficient_data"
    assert response.insight.refresh_status == "below_threshold"
    assert response.totals.question_count == 3
    assert not completions.calls
    assert session.commits == 0


@pytest.mark.asyncio
async def test_class_admin_can_set_and_update_student_task_grade() -> None:
    teacher = make_user("teacher")
    classroom = Class(
        id=uuid4(), teacher_id=teacher.id, name="Biology", join_code="AB12CD34"
    )
    student_id = uuid4()
    task = Task(
        id=uuid4(),
        class_id=classroom.id,
        title="Loops",
        description="Build a loop",
        theory="Loops repeat steps.",
    )
    enrollment = ClassEnrollment(class_id=classroom.id, student_id=student_id)
    grade_request = TeacherGradeRequest(grade=Decimal("8.5"), feedback="  Good work  ")
    session = FakeSession(
        [
            teacher,
            classroom,
            ClassAdmin(class_id=classroom.id, teacher_id=teacher.id),
            task,
            enrollment,
            None,
        ]
    )

    response = await set_student_task_grade(
        class_id=classroom.id,
        task_id=task.id,
        student_id=student_id,
        payload=grade_request,
        claims={"sub": str(teacher.id)},
        session=session,  # type: ignore[arg-type]
    )

    assert response.grade == Decimal("8.5")
    assert response.model_dump(mode="json")["grade"] == 8.5
    assert response.feedback == "Good work"
    assert response.graded_by == teacher.id
    assert session.commits == 1
    assert isinstance(session.added[0], StudentTaskProgress)
    assert session.added[0].status == "not_started"
    assert session.added[0].started_at is None

    existing_progress = session.added[0]
    update_session = FakeSession(
        [
            teacher,
            classroom,
            ClassAdmin(class_id=classroom.id, teacher_id=teacher.id),
            task,
            enrollment,
            existing_progress,
        ]
    )
    updated = await set_student_task_grade(
        class_id=classroom.id,
        task_id=task.id,
        student_id=student_id,
        payload=TeacherGradeRequest(grade=Decimal("9.0")),
        claims={"sub": str(teacher.id)},
        session=update_session,  # type: ignore[arg-type]
    )

    assert updated.grade == Decimal("9.0")
    assert existing_progress.teacher_grade == Decimal("9.0")
    assert update_session.commits == 1


@pytest.mark.asyncio
async def test_non_admin_cannot_grade_students_in_class() -> None:
    teacher = make_user("teacher")
    classroom = Class(
        id=uuid4(), teacher_id=teacher.id, name="Biology", join_code="AB12CD34"
    )
    session = FakeSession([teacher, classroom, None])

    with pytest.raises(HTTPException) as error:
        await set_student_task_grade(
            class_id=classroom.id,
            task_id=uuid4(),
            student_id=uuid4(),
            payload=TeacherGradeRequest(grade=Decimal("8.0")),
            claims={"sub": str(teacher.id)},
            session=session,  # type: ignore[arg-type]
        )

    assert error.value.status_code == 403
    assert session.commits == 0
