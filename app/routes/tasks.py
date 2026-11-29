from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_claims
from app.database import get_session
from app.models import (
    Class,
    ClassAdmin,
    ClassEnrollment,
    StudentAISession,
    StudentTaskProgress,
    Task,
    TaskEvent,
    TaskInitialNode,
    User,
)
from app.schemas.tasks import (
    CreateTaskRequest,
    HintAnswerRequest,
    HintQuestionRequest,
    HintQuestionResponse,
    HintResponse,
    RecordExecutionRequest,
    RecordExecutionResponse,
    SaveDraftRequest,
    StudentDraftResponse,
    TaskResponse,
    TutorSessionResponse,
)
from app.services.task_tutor import (
    TutorGenerationError,
    generate_hint as generate_ai_hint,
    generate_hint_question as generate_ai_hint_question,
)

router = APIRouter(tags=["tasks"])


async def _get_current_user(claims: dict[str, Any], session: AsyncSession) -> User:
    user = await session.scalar(select(User).where(User.id == UUID(claims["sub"])))
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No profile found; complete signup first",
        )
    return user


async def _ensure_class_access(
    user: User, class_id: UUID, session: AsyncSession
) -> None:
    if user.role == "teacher":
        membership = await session.scalar(
            select(ClassAdmin).where(
                ClassAdmin.class_id == class_id,
                ClassAdmin.teacher_id == user.id,
            )
        )
    elif user.role == "student":
        membership = await session.scalar(
            select(ClassEnrollment).where(
                ClassEnrollment.class_id == class_id,
                ClassEnrollment.student_id == user.id,
            )
        )
    else:
        membership = None

    if membership is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not a member or admin of this class",
        )


async def _get_authorized_task(
    task_id: UUID, user: User, session: AsyncSession
) -> Task:
    task = await session.scalar(select(Task).where(Task.id == task_id))
    if task is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Task not found"
        )
    await _ensure_class_access(user, task.class_id, session)
    return task


async def _get_tutor_session(
    student_id: UUID, task_id: UUID, session: AsyncSession
) -> StudentAISession | None:
    return await session.scalar(
        select(StudentAISession)
        .where(
            StudentAISession.student_id == student_id,
            StudentAISession.task_id == task_id,
        )
        .with_for_update()
    )


def _new_message(
    role: str, message_type: str, content: str, **context: Any
) -> dict[str, Any]:
    return {
        "role": role,
        "type": message_type,
        "content": content,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        **context,
    }


def _same_pending_context(
    pending_question: dict[str, Any], graph_snapshot: dict[str, Any], error_context: str | None
) -> bool:
    return (
        pending_question.get("graph_snapshot") == graph_snapshot
        and pending_question.get("error_context") == error_context
    )


def _get_ai_client(request: Request) -> tuple[Any, str]:
    client = getattr(request.app.state, "openai_client", None)
    if client is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI tutoring is not configured",
        )
    return client, getattr(request.app.state, "openai_model", "gpt-4o-mini")


def _ai_error() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail="The AI tutor could not generate a response; please retry",
    )


@router.post(
    "/classes/{class_id}/tasks",
    response_model=TaskResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_task(
    class_id: UUID,
    payload: CreateTaskRequest,
    claims: dict[str, Any] = Depends(get_current_claims),
    session: AsyncSession = Depends(get_session),
) -> Task:
    teacher = await _get_current_user(claims, session)
    if teacher.role != "teacher":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only teachers can create tasks",
        )

    classroom = await session.scalar(select(Class).where(Class.id == class_id))
    if classroom is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Class not found"
        )
    await _ensure_class_access(teacher, class_id, session)

    task = Task(
        class_id=class_id,
        title=payload.title,
        description=payload.description,
        theory=payload.theory,
        concept_tag=payload.concept_tag,
        starter_graph=payload.starter_graph,
        reference_graph=payload.reference_graph,
        test_cases=payload.test_cases,
        due_date=payload.due_date,
    )
    session.add(task)
    await session.flush()
    for node_index, node_data in enumerate(payload.starter_graph.get("nodes", [])):
        session.add(
            TaskInitialNode(
                task_id=task.id,
                node_index=node_index,
                node_id=(
                    node_data.get("id")
                    if isinstance(node_data.get("id"), str)
                    else None
                ),
                node_type=(
                    node_data.get("type")
                    if isinstance(node_data.get("type"), str)
                    else None
                ),
                node_data=node_data,
                position_x=node_data.get("x"),
                position_y=node_data.get("y"),
            )
        )
    await session.commit()
    await session.refresh(task)
    return task


@router.get(
    "/classes/{class_id}/tasks", response_model=list[TaskResponse]
)
async def list_class_tasks(
    class_id: UUID,
    claims: dict[str, Any] = Depends(get_current_claims),
    session: AsyncSession = Depends(get_session),
) -> list[TaskResponse]:
    user = await _get_current_user(claims, session)
    classroom = await session.scalar(select(Class).where(Class.id == class_id))
    if classroom is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Class not found"
        )
    await _ensure_class_access(user, class_id, session)

    result = await session.execute(
        select(Task)
        .where(Task.class_id == class_id)
        .order_by(Task.created_at.desc())
    )
    tasks = [row[0] for row in result.all()]

    # If student, attach their personal progress/grade to each task
    progress_map = {}
    if user.role == "student":
        progress_result = await session.execute(
            select(StudentTaskProgress).where(
                StudentTaskProgress.student_id == user.id,
                StudentTaskProgress.task_id.in_([t.id for t in tasks]) if tasks else False,
            )
        )
        for p in progress_result.scalars().all():
            progress_map[p.task_id] = p

    responses = []
    for t in tasks:
        p = progress_map.get(t.id)
        resp = TaskResponse(
            id=t.id,
            class_id=t.class_id,
            title=t.title,
            description=t.description,
            theory=t.theory,
            concept_tag=t.concept_tag,
            starter_graph=t.starter_graph,
            test_cases=t.test_cases,
            due_date=t.due_date,
            created_at=t.created_at,
            student_status=p.status if p else None,
            student_grade=float(p.teacher_grade) if p and p.teacher_grade is not None else None,
            student_feedback=p.teacher_feedback if p else None,
        )
        responses.append(resp)

    return responses


@router.get(
    "/classes/{class_id}/tasks/{task_id}", response_model=TaskResponse
)
async def get_class_task(
    class_id: UUID,
    task_id: UUID,
    claims: dict[str, Any] = Depends(get_current_claims),
    session: AsyncSession = Depends(get_session),
) -> TaskResponse:
    user = await _get_current_user(claims, session)
    task = await session.scalar(
        select(Task).where(Task.id == task_id, Task.class_id == class_id)
    )
    if task is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Task not found"
        )
    await _ensure_class_access(user, class_id, session)
    student_grade = None
    student_status = None
    student_feedback = None
    if user.role == "student":
        progress = await session.scalar(
            select(StudentTaskProgress)
            .where(
                StudentTaskProgress.student_id == user.id,
                StudentTaskProgress.task_id == task.id,
            )
            .with_for_update()
        )
        if progress is None:
            progress = StudentTaskProgress(
                student_id=user.id,
                task_id=task.id,
                started_at=datetime.now(timezone.utc),
            )
            session.add(progress)
            await session.commit()
        elif progress.started_at is None:
            progress.started_at = datetime.now(timezone.utc)
            await session.commit()

        student_status = progress.status
        student_grade = float(progress.teacher_grade) if progress.teacher_grade is not None else None
        student_feedback = progress.teacher_feedback

    resp = TaskResponse.model_validate(task)
    resp.student_status = student_status
    resp.student_grade = student_grade
    resp.student_feedback = student_feedback
    return resp


@router.get(
    "/tasks/{task_id}/tutor-session", response_model=TutorSessionResponse
)
async def get_task_tutor_session(
    task_id: UUID,
    claims: dict[str, Any] = Depends(get_current_claims),
    session: AsyncSession = Depends(get_session),
) -> TutorSessionResponse:
    student = await _get_current_user(claims, session)
    if student.role != "student":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only students can access a tutor session",
        )
    task = await _get_authorized_task(task_id, student, session)
    ai_session = await _get_tutor_session(student.id, task.id, session)
    messages = ai_session.messages if ai_session is not None else []
    return TutorSessionResponse(
        messages=messages,
        hint_count=ai_session.current_hint_level if ai_session is not None else 0,
    )


@router.post(
    "/tasks/{task_id}/hints/question", response_model=HintQuestionResponse
)
async def generate_hint_question(
    task_id: UUID,
    payload: HintQuestionRequest,
    request: Request,
    claims: dict[str, Any] = Depends(get_current_claims),
    session: AsyncSession = Depends(get_session),
) -> HintQuestionResponse:
    student = await _get_current_user(claims, session)
    if student.role != "student":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only students can request tutoring",
        )
    task = await _get_authorized_task(task_id, student, session)
    ai_session = await _get_tutor_session(student.id, task.id, session)
    history = ai_session.messages if ai_session is not None else []
    if (
        history
        and history[-1].get("type") == "question"
        and _same_pending_context(history[-1], payload.graph_snapshot, payload.error_context)
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Answer the pending tutor question or change your graph before requesting another",
        )

    client, model = _get_ai_client(request)
    try:
        question = await generate_ai_hint_question(
            client,
            model=model,
            task=task,
            graph_snapshot=payload.graph_snapshot,
            error_context=payload.error_context,
            history=history,
        )
    except TutorGenerationError as error:
        raise _ai_error() from error

    next_messages = [
        *history,
        _new_message(
            "ai",
            "question",
            question,
            graph_snapshot=payload.graph_snapshot,
            error_context=payload.error_context,
        ),
    ]
    if ai_session is None:
        ai_session = StudentAISession(
            student_id=student.id,
            task_id=task.id,
            messages=next_messages,
            current_hint_level=0,
        )
        session.add(ai_session)
    else:
        ai_session.messages = next_messages
    await session.commit()
    return HintQuestionResponse(question=question, hint_count=ai_session.current_hint_level)


@router.post("/tasks/{task_id}/hints/unlock", response_model=HintResponse)
async def unlock_task_hint(
    task_id: UUID,
    payload: HintAnswerRequest,
    request: Request,
    claims: dict[str, Any] = Depends(get_current_claims),
    session: AsyncSession = Depends(get_session),
) -> HintResponse:
    student = await _get_current_user(claims, session)
    if student.role != "student":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only students can unlock hints",
        )
    task = await _get_authorized_task(task_id, student, session)
    ai_session = await _get_tutor_session(student.id, task.id, session)
    history = ai_session.messages if ai_session is not None else []
    if not history or history[-1].get("type") != "question":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Request and answer a tutor question before unlocking a hint",
        )

    question = history[-1]["content"]
    if not _same_pending_context(history[-1], payload.graph_snapshot, payload.error_context):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Your graph or execution feedback changed; request a new tutor question for the current state",
        )
    client, model = _get_ai_client(request)
    try:
        hint = await generate_ai_hint(
            client,
            model=model,
            task=task,
            question=question,
            answer=payload.answer,
            graph_snapshot=payload.graph_snapshot,
            error_context=payload.error_context,
            history=history,
        )
    except TutorGenerationError as error:
        raise _ai_error() from error

    hint_count = ai_session.current_hint_level + 1
    ai_session.messages = [
        *history,
        _new_message("student", "answer", payload.answer),
        _new_message("ai", "hint", hint),
    ]
    ai_session.current_hint_level = hint_count
    await session.commit()
    return HintResponse(hint=hint, hint_count=hint_count)


@router.post("/tasks/{task_id}/executions", response_model=RecordExecutionResponse)
async def record_task_execution(
    task_id: UUID,
    payload: RecordExecutionRequest,
    claims: dict[str, Any] = Depends(get_current_claims),
    session: AsyncSession = Depends(get_session),
) -> RecordExecutionResponse:
    user = await _get_current_user(claims, session)
    task = await session.scalar(select(Task).where(Task.id == task_id))
    if task is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Task not found"
        )
    await _ensure_class_access(user, task.class_id, session)

    event = TaskEvent(
        class_id=task.class_id,
        task_id=task.id,
        student_id=user.id,
        event_type=payload.event_type,
        error_category=payload.error_category,
        error_node_id=payload.error_node_id,
        error_detail=payload.error_detail,
        graph_snapshot=payload.graph_snapshot,
        created_at=datetime.now(timezone.utc),
    )
    session.add(event)

    # Auto-update student progress and attempts
    if user.role == "student":
        progress = await session.scalar(
            select(StudentTaskProgress).where(
                StudentTaskProgress.student_id == user.id,
                StudentTaskProgress.task_id == task.id,
            )
        )
        if progress is not None:
            progress.attempts_count += 1
            if payload.graph_snapshot:
                progress.current_graph = payload.graph_snapshot
            if payload.event_type == "RUN_SUCCESS":
                progress.status = "solved"
                if progress.solved_at is None:
                    progress.solved_at = datetime.now(timezone.utc)
                if progress.teacher_grade is None:
                    progress.teacher_grade = 10.0

    await session.commit()

    return RecordExecutionResponse(recorded=True, event_type=payload.event_type)


@router.get(
    "/tasks/{task_id}/draft", response_model=StudentDraftResponse
)
async def get_task_draft(
    task_id: UUID,
    claims: dict[str, Any] = Depends(get_current_claims),
    session: AsyncSession = Depends(get_session),
) -> StudentDraftResponse:
    user = await _get_current_user(claims, session)
    task = await session.scalar(select(Task).where(Task.id == task_id))
    if task is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    await _ensure_class_access(user, task.class_id, session)

    progress = await session.scalar(
        select(StudentTaskProgress).where(
            StudentTaskProgress.student_id == user.id,
            StudentTaskProgress.task_id == task.id,
        )
    )
    if progress is None:
        return StudentDraftResponse(
            graph={"nodes": [], "edges": []},
            status="in_progress",
            hints_used_count=0,
            attempts_count=0,
            started_at=None,
            solved_at=None,
        )

    return StudentDraftResponse(
        graph=progress.current_graph or {"nodes": [], "edges": []},
        status=progress.status,
        hints_used_count=progress.hints_used_count,
        attempts_count=progress.attempts_count,
        started_at=progress.started_at,
        solved_at=progress.solved_at,
        teacher_grade=float(progress.teacher_grade) if progress.teacher_grade is not None else None,
        teacher_feedback=progress.teacher_feedback,
    )


@router.get(
    "/classes/{class_id}/tasks/{task_id}/students/{student_id}/submission",
    response_model=StudentDraftResponse,
)
async def get_student_submission(
    class_id: UUID,
    task_id: UUID,
    student_id: UUID,
    claims: dict[str, Any] = Depends(get_current_claims),
    session: AsyncSession = Depends(get_session),
) -> StudentDraftResponse:
    teacher = await _get_current_user(claims, session)
    if teacher.role != "teacher":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only teachers can inspect student implementations",
        )
    await _ensure_class_access(teacher, class_id, session)

    task = await session.scalar(
        select(Task).where(Task.id == task_id, Task.class_id == class_id)
    )
    if task is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")

    progress = await session.scalar(
        select(StudentTaskProgress).where(
            StudentTaskProgress.student_id == student_id,
            StudentTaskProgress.task_id == task_id,
        )
    )
    if progress is None:
        return StudentDraftResponse(
            graph={"nodes": [], "edges": []},
            status="not_started",
            hints_used_count=0,
            attempts_count=0,
            started_at=None,
            solved_at=None,
        )

    return StudentDraftResponse(
        graph=progress.current_graph or {"nodes": [], "edges": []},
        status=progress.status,
        hints_used_count=progress.hints_used_count,
        attempts_count=progress.attempts_count,
        started_at=progress.started_at,
        solved_at=progress.solved_at,
        teacher_grade=float(progress.teacher_grade) if progress.teacher_grade is not None else None,
        teacher_feedback=progress.teacher_feedback,
    )


@router.put(
    "/tasks/{task_id}/draft", response_model=StudentDraftResponse
)
async def save_task_draft(
    task_id: UUID,
    payload: SaveDraftRequest,
    claims: dict[str, Any] = Depends(get_current_claims),
    session: AsyncSession = Depends(get_session),
) -> StudentDraftResponse:
    user = await _get_current_user(claims, session)
    task = await session.scalar(select(Task).where(Task.id == task_id))
    if task is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    await _ensure_class_access(user, task.class_id, session)

    progress = await session.scalar(
        select(StudentTaskProgress).where(
            StudentTaskProgress.student_id == user.id,
            StudentTaskProgress.task_id == task.id,
        )
    )
    if progress is None:
        progress = StudentTaskProgress(
            student_id=user.id,
            task_id=task.id,
            current_graph=payload.graph,
            status=payload.status or "in_progress",
            started_at=datetime.now(timezone.utc),
        )
        session.add(progress)
    else:
        progress.current_graph = payload.graph
        if payload.status:
            progress.status = payload.status
            if payload.status == "solved" and progress.solved_at is None:
                progress.solved_at = datetime.now(timezone.utc)

    await session.commit()
    await session.refresh(progress)

    return StudentDraftResponse(
        graph=progress.current_graph or {"nodes": [], "edges": []},
        status=progress.status,
        hints_used_count=progress.hints_used_count,
        attempts_count=progress.attempts_count,
        started_at=progress.started_at,
        solved_at=progress.solved_at,
        teacher_grade=float(progress.teacher_grade) if progress.teacher_grade is not None else None,
        teacher_feedback=progress.teacher_feedback,
    )


@router.get(
    "/classes/{class_id}/tasks/{task_id}/students/{student_id}/submission",
    response_model=StudentDraftResponse,
)
async def get_student_submission(
    class_id: UUID,
    task_id: UUID,
    student_id: UUID,
    claims: dict[str, Any] = Depends(get_current_claims),
    session: AsyncSession = Depends(get_session),
) -> StudentDraftResponse:
    teacher = await _get_current_user(claims, session)
    if teacher.role != "teacher":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only teachers can inspect student implementations",
        )
    await _ensure_class_access(teacher, class_id, session)

    task = await session.scalar(
        select(Task).where(Task.id == task_id, Task.class_id == class_id)
    )
    if task is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")

    progress = await session.scalar(
        select(StudentTaskProgress).where(
            StudentTaskProgress.student_id == student_id,
            StudentTaskProgress.task_id == task_id,
        )
    )
    if progress is None:
        return StudentDraftResponse(
            graph={"nodes": [], "edges": []},
            status="not_started",
            hints_used_count=0,
            attempts_count=0,
            started_at=None,
            solved_at=None,
        )

    return StudentDraftResponse(
        graph=progress.current_graph or {"nodes": [], "edges": []},
        status=progress.status,
        hints_used_count=progress.hints_used_count,
        attempts_count=progress.attempts_count,
        started_at=progress.started_at,
        solved_at=progress.solved_at,
        teacher_grade=float(progress.teacher_grade) if progress.teacher_grade is not None else None,
        teacher_feedback=progress.teacher_feedback,
    )
