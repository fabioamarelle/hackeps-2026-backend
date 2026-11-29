from collections.abc import Iterable, Iterator
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_claims
from app.database import get_session
from app.models import (
    Class,
    ClassAdmin,
    ClassAIInsight,
    ClassEnrollment,
    StudentAISession,
    StudentTaskProgress,
    Task,
    TaskEvent,
    User,
)
from app.schemas.analytics import (
    ClassAnalyticsResponse,
    TeacherGradeRequest,
    TeacherGradeResponse,
)
from app.services.class_analytics import (
    InsightGenerationError,
    build_class_analytics,
    build_insight_context,
    build_insight_patterns,
    generate_class_insight,
)

router = APIRouter(tags=["analytics"])


def _validate_period(start_at: datetime | None, end_at: datetime | None) -> None:
    for value in (start_at, end_at):
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Period filters must include a timezone",
            )
    if start_at is not None and end_at is not None and start_at >= end_at:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="end_at must be later than start_at",
        )


def _iter_tutor_message_events(ai_sessions: Iterable[Any]) -> Iterator[Any]:
    for ai_session in ai_sessions:
        if not isinstance(ai_session.messages, list):
            continue
        for message in ai_session.messages:
            if not isinstance(message, dict):
                continue
            message_role = message.get("role")
            message_type = message.get("type")
            if (
                not isinstance(message_role, str)
                or not isinstance(message_type, str)
                or message_type not in {"question", "answer", "hint"}
            ):
                continue
            yield SimpleNamespace(
                student_id=ai_session.student_id,
                task_id=ai_session.task_id,
                message_role=message_role,
                message_type=message_type,
                message_timestamp=message.get("timestamp"),
            )


async def _get_or_generate_insight(
    report: dict[str, Any],
    *,
    request: Request,
    session: AsyncSession,
    filtered: bool,
) -> dict[str, Any]:
    latest = await session.scalar(
        select(ClassAIInsight)
        .where(
            ClassAIInsight.class_id == report["class_id"],
            ClassAIInsight.task_id.is_(None),
        )
        .order_by(ClassAIInsight.created_at.desc())
        .limit(1)
    )
    totals = report["totals"]
    event_count = (
        totals["question_count"]
        + totals["answer_count"]
        + totals["hint_count"]
    )
    state = request.app.state
    refresh_status = "filtered"
    if not filtered:
        min_events = getattr(state, "analytics_min_events", 12)
        min_students = getattr(state, "analytics_min_active_students", 3)
        min_new_events = getattr(state, "analytics_min_new_events", 8)
        eligible = (
            event_count >= min_events and totals["active_students"] >= min_students
        )
        enough_new_events = latest is None or (
            event_count - latest.analyzed_events_count >= min_new_events
        )
        if not eligible:
            refresh_status = "below_threshold"
        elif not enough_new_events:
            refresh_status = "cached"
        else:
            client = getattr(state, "openai_client", None)
            if client is None:
                refresh_status = "not_configured"
            else:
                try:
                    summary, recommendations = await generate_class_insight(
                        client,
                        model=getattr(state, "openai_model", "gpt-4o-mini"),
                        aggregate_context=build_insight_context(report),
                    )
                except InsightGenerationError:
                    refresh_status = "generation_failed"
                else:
                    insight = ClassAIInsight(
                        class_id=report["class_id"],
                        task_id=None,
                        detected_patterns=build_insight_patterns(
                            report, recommendations
                        ),
                        objective_summary=summary,
                        analyzed_events_count=event_count,
                    )
                    session.add(insight)
                    try:
                        await session.commit()
                        await session.refresh(insight)
                    except SQLAlchemyError:
                        await session.rollback()
                        refresh_status = "generation_failed"
                    else:
                        latest = insight
                        refresh_status = "generated"

    if latest is not None:
        detected_patterns = latest.detected_patterns or []
        recommendations = [
            pattern["pattern"]
            for pattern in detected_patterns
            if isinstance(pattern, dict)
            and pattern.get("kind") == "recommendation"
            and isinstance(pattern.get("pattern"), str)
        ]
        insight_status = "available"
        objective_summary = latest.objective_summary
        analyzed_events_count = latest.analyzed_events_count
        created_at = latest.created_at
    else:
        detected_patterns = []
        recommendations = []
        objective_summary = None
        analyzed_events_count = 0
        created_at = None
        if refresh_status == "not_configured":
            insight_status = "not_configured"
        elif refresh_status == "generation_failed":
            insight_status = "generation_failed"
        else:
            insight_status = "insufficient_data"

    return {
        "status": insight_status,
        "refresh_status": refresh_status,
        "objective_summary": objective_summary,
        "detected_patterns": detected_patterns,
        "recommendations": recommendations,
        "analyzed_events_count": analyzed_events_count,
        "created_at": created_at,
    }


@router.get(
    "/classes/{class_id}/analytics",
    response_model=ClassAnalyticsResponse,
)
async def get_class_analytics(
    class_id: UUID,
    request: Request,
    task_id: UUID | None = None,
    start_at: datetime | None = None,
    end_at: datetime | None = None,
    claims: dict[str, Any] = Depends(get_current_claims),
    session: AsyncSession = Depends(get_session),
) -> ClassAnalyticsResponse:
    _validate_period(start_at, end_at)
    user = await session.scalar(select(User).where(User.id == UUID(claims["sub"])))
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No profile found; complete signup first",
        )
    if user.role != "teacher":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only teachers can access class analytics",
        )

    classroom = await session.scalar(select(Class).where(Class.id == class_id))
    if classroom is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Class not found"
        )
    class_admin = await session.scalar(
        select(ClassAdmin).where(
            ClassAdmin.class_id == class_id,
            ClassAdmin.teacher_id == user.id,
        )
    )
    if class_admin is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not an admin of this class",
        )

    roster_result = await session.execute(
        select(
            ClassEnrollment.student_id.label("student_id"),
            User.full_name.label("full_name"),
        )
        .join(User, User.id == ClassEnrollment.student_id)
        .where(ClassEnrollment.class_id == class_id)
        .order_by(User.full_name, User.id)
    )
    roster = [(row.student_id, row.full_name) for row in roster_result.all()]

    task_statement = select(Task.id, Task.title, Task.concept_tag).where(
        Task.class_id == class_id
    )
    if task_id is not None:
        task_statement = task_statement.where(Task.id == task_id)
    task_result = await session.execute(
        task_statement.order_by(Task.created_at, Task.id)
    )
    tasks = [
        SimpleNamespace(id=row.id, title=row.title, concept_tag=row.concept_tag)
        for row in task_result.all()
    ]
    if task_id is not None and not tasks:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Task not found"
        )

    session_rows: list[Any] = []
    message_rows: Iterable[Any] = ()
    execution_rows: list[Any] = []
    progress_rows: list[Any] = []
    student_ids = [student_id for student_id, _ in roster]
    task_ids = [task.id for task in tasks]
    if student_ids and task_ids:
        session_result = await session.execute(
            select(
                StudentAISession.student_id,
                StudentAISession.task_id,
                StudentAISession.current_hint_level,
                StudentAISession.messages,
            ).where(
                StudentAISession.student_id.in_(student_ids),
                StudentAISession.task_id.in_(task_ids),
            )
        )
        session_rows = [
            SimpleNamespace(
                student_id=row.student_id,
                task_id=row.task_id,
                current_hint_level=row.current_hint_level,
                messages=row.messages,
            )
            for row in session_result.all()
        ]
        message_rows = _iter_tutor_message_events(session_rows)

        execution_statement = select(
            TaskEvent.student_id,
            TaskEvent.task_id,
            TaskEvent.event_type,
            TaskEvent.error_category,
            TaskEvent.error_node_id,
            TaskEvent.created_at,
        ).where(
            TaskEvent.class_id == class_id,
            TaskEvent.student_id.in_(student_ids),
            TaskEvent.task_id.in_(task_ids),
            TaskEvent.event_type.in_(["RUN_SUCCESS", "RUN_ERROR"]),
        )
        if start_at is not None:
            execution_statement = execution_statement.where(
                TaskEvent.created_at >= start_at
            )
        if end_at is not None:
            execution_statement = execution_statement.where(
                TaskEvent.created_at < end_at
            )
        execution_result = await session.execute(execution_statement)
        execution_rows = [
            SimpleNamespace(
                student_id=row.student_id,
                task_id=row.task_id,
                event_type=row.event_type,
                error_category=row.error_category,
                error_node_id=row.error_node_id,
                created_at=row.created_at,
            )
            for row in execution_result.all()
        ]

        progress_result = await session.execute(
            select(
                StudentTaskProgress.student_id,
                StudentTaskProgress.task_id,
                StudentTaskProgress.started_at,
                StudentTaskProgress.solved_at,
                StudentTaskProgress.teacher_grade,
                StudentTaskProgress.teacher_feedback,
                StudentTaskProgress.graded_at,
            ).where(
                StudentTaskProgress.student_id.in_(student_ids),
                StudentTaskProgress.task_id.in_(task_ids),
            )
        )
        progress_rows = [
            SimpleNamespace(
                student_id=row.student_id,
                task_id=row.task_id,
                started_at=row.started_at,
                solved_at=row.solved_at,
                teacher_grade=row.teacher_grade,
                teacher_feedback=row.teacher_feedback,
                graded_at=row.graded_at,
            )
            for row in progress_result.all()
        ]

    report = build_class_analytics(
        class_id=class_id,
        roster=roster,
        tasks=tasks,
        sessions=session_rows,
        message_events=message_rows,
        start_at=start_at,
        end_at=end_at,
        execution_events=execution_rows,
        progress_records=progress_rows,
    )
    report["filters"]["task_id"] = task_id
    report["insight"] = await _get_or_generate_insight(
        report,
        request=request,
        session=session,
        filtered=task_id is not None or start_at is not None or end_at is not None,
    )
    return ClassAnalyticsResponse.model_validate(report)


@router.put(
    "/classes/{class_id}/tasks/{task_id}/students/{student_id}/grade",
    response_model=TeacherGradeResponse,
)
async def set_student_task_grade(
    class_id: UUID,
    task_id: UUID,
    student_id: UUID,
    payload: TeacherGradeRequest,
    claims: dict[str, Any] = Depends(get_current_claims),
    session: AsyncSession = Depends(get_session),
) -> TeacherGradeResponse:
    teacher = await session.scalar(select(User).where(User.id == UUID(claims["sub"])))
    if teacher is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No profile found; complete signup first",
        )
    if teacher.role != "teacher":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only teachers can grade student tasks",
        )

    classroom = await session.scalar(select(Class).where(Class.id == class_id))
    if classroom is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Class not found"
        )
    class_admin = await session.scalar(
        select(ClassAdmin).where(
            ClassAdmin.class_id == class_id,
            ClassAdmin.teacher_id == teacher.id,
        )
    )
    if class_admin is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not an admin of this class",
        )

    task = await session.scalar(
        select(Task).where(Task.id == task_id, Task.class_id == class_id)
    )
    if task is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Task not found"
        )
    enrollment = await session.scalar(
        select(ClassEnrollment).where(
            ClassEnrollment.class_id == class_id,
            ClassEnrollment.student_id == student_id,
        )
    )
    if enrollment is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Student is not enrolled in this class",
        )

    progress = await session.scalar(
        select(StudentTaskProgress)
        .where(
            StudentTaskProgress.student_id == student_id,
            StudentTaskProgress.task_id == task_id,
        )
        .with_for_update()
    )
    now = datetime.now(timezone.utc)
    if progress is None:
        progress = StudentTaskProgress(
            student_id=student_id,
            task_id=task_id,
            status="not_started",
        )
        session.add(progress)
    progress.teacher_grade = payload.grade
    progress.teacher_feedback = payload.feedback
    progress.graded_by = teacher.id
    progress.graded_at = now
    await session.commit()
    return TeacherGradeResponse(
        class_id=class_id,
        task_id=task_id,
        student_id=student_id,
        grade=float(payload.grade),
        feedback=payload.feedback,
        graded_by=teacher.id,
        graded_at=now,
    )