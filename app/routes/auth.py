import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_session
from app.models import User
from app.schemas.auth import AuthResponse, LoginRequest, SignupRequest
from app.security import create_access_token, hash_password, verify_password

router = APIRouter(prefix="/auth", tags=["auth"])
_DUMMY_PASSWORD_HASH = hash_password("invalid-login-timing-placeholder")


def _auth_response(request: Request, user: User) -> AuthResponse:
    access_token = create_access_token(
        user.id,
        user.email,
        user.role,
        request.app.state.jwt_secret_key,
        expires_in_minutes=request.app.state.jwt_access_token_expire_minutes,
    )
    return AuthResponse(token=access_token, user=user)


@router.post(
    "/migrate", status_code=status.HTTP_200_OK
)
async def run_migrations(
    session: AsyncSession = Depends(get_session),
) -> dict[str, str]:
    from sqlalchemy import text
    statements = [
        "ALTER TABLE student_task_progress ADD COLUMN IF NOT EXISTS started_at TIMESTAMPTZ;",
        "ALTER TABLE student_task_progress ADD COLUMN IF NOT EXISTS teacher_grade NUMERIC(3, 1);",
        "ALTER TABLE student_task_progress ADD COLUMN IF NOT EXISTS teacher_feedback TEXT;",
        "ALTER TABLE student_task_progress ADD COLUMN IF NOT EXISTS graded_by UUID REFERENCES users(id) ON DELETE SET NULL;",
        "ALTER TABLE student_task_progress ADD COLUMN IF NOT EXISTS graded_at TIMESTAMPTZ;",
        "ALTER TABLE class_ai_insights ALTER COLUMN task_id DROP NOT NULL;",
        """
        CREATE TABLE IF NOT EXISTS task_events (
            id UUID DEFAULT gen_random_uuid(),
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            class_id UUID NOT NULL REFERENCES classes(id) ON DELETE CASCADE,
            task_id UUID NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
            student_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            event_type VARCHAR(30) NOT NULL,
            error_category VARCHAR(50),
            error_node_id VARCHAR(100),
            error_detail TEXT,
            hint_level INTEGER,
            graph_snapshot JSONB,
            PRIMARY KEY (id, created_at)
        );
        """
    ]
    try:
        for stmt in statements:
            await session.execute(text(stmt))
        await session.commit()
        return {"status": "ok", "message": "All migrations applied successfully!"}
    except Exception as e:
        await session.rollback()
        return {"status": "error", "message": str(e)}


@router.post(
    "/seed-analytics", status_code=status.HTTP_200_OK
)
async def seed_analytics(
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    from datetime import datetime, timezone
    import random
    from sqlalchemy import select, text
    from app.models import Class, ClassEnrollment, Task, TaskEvent, StudentAISession

    try:
        # Find the populated class
        classes_result = await session.execute(
            select(Class).where(Class.name.ilike("%Algorithmic Foundations%"))
        )
        classroom = classes_result.scalar_one_or_none()
        if not classroom:
            classes_result = await session.execute(select(Class).limit(1))
            classroom = classes_result.scalar_one_or_none()
            if not classroom:
                return {"status": "error", "message": "No class found"}

        class_id = classroom.id

        # Get enrolled students
        enrollments_result = await session.execute(
            select(ClassEnrollment.student_id).where(ClassEnrollment.class_id == class_id)
        )
        student_ids = [row[0] for row in enrollments_result.all()]
        if not student_ids:
            return {"status": "error", "message": "No students enrolled in class"}

        # Get tasks
        tasks_result = await session.execute(
            select(Task).where(Task.class_id == class_id)
        )
        tasks = [row[0] for row in tasks_result.all()]
        if not tasks:
            return {"status": "error", "message": "No tasks in class"}

        now_utc = datetime.now(timezone.utc)
        now_iso = now_utc.isoformat()

        events_added = 0
        sessions_updated = 0

        # Ensure each student has runs (RUN_SUCCESS, RUN_ERROR) and hint sessions
        for student_id in student_ids:
            for task in tasks:
                num_passes = random.randint(2, 6)
                num_errors = random.randint(1, 4)

                for _ in range(num_passes):
                    event = TaskEvent(
                        class_id=class_id,
                        task_id=task.id,
                        student_id=student_id,
                        event_type="RUN_SUCCESS",
                        created_at=now_utc,
                    )
                    session.add(event)
                    events_added += 1

                error_categories = ["SYNTAX_ERROR", "RUNTIME_EXCEPTION", "INFINITE_LOOP", "TYPE_MISMATCH"]
                for _ in range(num_errors):
                    event = TaskEvent(
                        class_id=class_id,
                        task_id=task.id,
                        student_id=student_id,
                        event_type="RUN_ERROR",
                        created_at=now_utc,
                        error_category=random.choice(error_categories),
                        error_node_id=f"node_{random.randint(1, 8)}",
                        error_detail="Simulated test run error for analytics verification",
                    )
                    session.add(event)
                    events_added += 1

                ai_session_result = await session.execute(
                    select(StudentAISession).where(
                        StudentAISession.student_id == student_id,
                        StudentAISession.task_id == task.id,
                    )
                )
                ai_session = ai_session_result.scalar_one_or_none()

                hint_count = random.randint(1, 4)
                messages = [
                    {
                        "role": "student",
                        "type": "question",
                        "content": "How should I structure the traversal condition?",
                        "timestamp": now_iso,
                    },
                    {
                        "role": "ai",
                        "type": "hint",
                        "content": "Consider tracking the previous node and updating references in a single pass.",
                        "timestamp": now_iso,
                    },
                ]
                if hint_count >= 2:
                    messages.extend([
                        {
                            "role": "student",
                            "type": "question",
                            "content": "What happens if the head pointer is null?",
                            "timestamp": now_iso,
                        },
                        {
                            "role": "ai",
                            "type": "hint",
                            "content": "Handle the edge case where the list is empty by returning early.",
                            "timestamp": now_iso,
                        },
                    ])
                if hint_count >= 3:
                    messages.append({
                        "role": "ai",
                        "type": "hint",
                        "content": "Double check that your loop terminates when curr reaches the tail.",
                        "timestamp": now_iso,
                    })

                if ai_session:
                    ai_session.messages = messages
                    ai_session.current_hint_level = hint_count
                else:
                    ai_session = StudentAISession(
                        student_id=student_id,
                        task_id=task.id,
                        current_hint_level=hint_count,
                        messages=messages,
                    )
                    session.add(ai_session)
                sessions_updated += 1

        await session.commit()
        return {
            "status": "ok",
            "class_id": str(class_id),
            "students_count": len(student_ids),
            "events_added": events_added,
            "sessions_updated": sessions_updated,
        }
    except Exception as e:
        await session.rollback()
        import traceback
        return {"status": "error", "message": str(e), "traceback": traceback.format_exc()}
        "status": "ok",
        "class_id": str(class_id),
        "students_count": len(student_ids),
        "events_added": events_added,
        "sessions_updated": sessions_updated,
    }


@router.post(
    "/signup", response_model=AuthResponse, status_code=status.HTTP_201_CREATED
)
async def signup(
    payload: SignupRequest,
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> AuthResponse:
    existing_user = await session.scalar(
        select(User).where(func.lower(User.email) == payload.email)
    )
    if existing_user is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists",
        )

    user = User(
        email=payload.email,
        full_name=payload.full_name,
        password_hash=await asyncio.to_thread(
            hash_password, payload.password.get_secret_value()
        ),
        role=payload.role,
    )
    session.add(user)
    try:
        await session.commit()
    except IntegrityError as error:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists",
        ) from error
    await session.refresh(user)
    return _auth_response(request, user)


@router.post("/login", response_model=AuthResponse)
async def login(
    payload: LoginRequest,
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> AuthResponse:
    user = await session.scalar(
        select(User).where(func.lower(User.email) == payload.email)
    )
    candidate_hash = user.password_hash if user is not None else _DUMMY_PASSWORD_HASH
    valid_password = await asyncio.to_thread(
        verify_password, payload.password.get_secret_value(), candidate_hash
    )
    if user is None or not valid_password:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return _auth_response(request, user)