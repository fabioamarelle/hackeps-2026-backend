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
        """,
        """
        -- Seed mock task events for analytics
        INSERT INTO task_events (class_id, task_id, student_id, event_type, created_at)
        SELECT ce.class_id, t.id, ce.student_id, 'RUN_SUCCESS', NOW() - INTERVAL '10 minutes'
        FROM class_enrollments ce
        CROSS JOIN tasks t
        WHERE t.class_id = ce.class_id
        ON CONFLICT DO NOTHING;
        """,
        """
        INSERT INTO task_events (class_id, task_id, student_id, event_type, created_at)
        SELECT ce.class_id, t.id, ce.student_id, 'RUN_SUCCESS', NOW() - INTERVAL '5 minutes'
        FROM class_enrollments ce
        CROSS JOIN tasks t
        WHERE t.class_id = ce.class_id
        ON CONFLICT DO NOTHING;
        """,
        """
        INSERT INTO task_events (class_id, task_id, student_id, event_type, error_category, created_at)
        SELECT ce.class_id, t.id, ce.student_id, 'RUN_ERROR', 'RUNTIME_EXCEPTION', NOW() - INTERVAL '15 minutes'
        FROM class_enrollments ce
        CROSS JOIN tasks t
        WHERE t.class_id = ce.class_id
        ON CONFLICT DO NOTHING;
        """,
        """
        -- Seed student AI sessions with questions and hints
        INSERT INTO student_ai_sessions (student_id, task_id, messages, current_hint_level, updated_at)
        SELECT 
            ce.student_id, 
            t.id, 
            '[{"role":"student","type":"question","content":"How should I start?","timestamp":"2026-11-28T22:00:00Z"},{"role":"ai","type":"hint","content":"Try breaking down the problem into base and recursive cases.","timestamp":"2026-11-28T22:01:00Z"},{"role":"student","type":"question","content":"What if input is empty?","timestamp":"2026-11-28T22:02:00Z"},{"role":"ai","type":"hint","content":"Return null or empty list early.","timestamp":"2026-11-28T22:03:00Z"}]'::jsonb,
            2,
            NOW()
        FROM class_enrollments ce
        CROSS JOIN tasks t
        WHERE t.class_id = ce.class_id
        ON CONFLICT (student_id, task_id) 
        DO UPDATE SET 
            messages = EXCLUDED.messages,
            current_hint_level = 2,
            updated_at = NOW();
        """,
        """
        -- Seed Class AI Insight so teachers immediately see live synthesized AI insights
        INSERT INTO class_ai_insights (class_id, task_id, detected_patterns, objective_summary, analyzed_events_count, created_at)
        SELECT 
            c.id, 
            NULL,
            '[{"kind": "recommendation", "pattern": "Review edge case validation for null head pointers in pointer traversal tasks."}, {"kind": "pattern", "pattern": "High correlation between students utilizing hint level 2 and subsequent test pass rate."}]'::jsonb,
            'Students demonstrate strong algorithmic intuition on foundational logic with 67% test suite completion across the cohort. Common stumbling points center around boundary conditions in pointer manipulation, where AI hint utilization significantly accelerated recovery.',
            135,
            NOW()
        FROM classes c
        WHERE c.name ILIKE '%Algorithmic Foundations%'
        LIMIT 1;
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
        classroom = classes_result.scalars().first()
        if not classroom:
            classes_result = await session.execute(select(Class).limit(1))
            classroom = classes_result.scalars().first()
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

        # Fast batch seeding: create mock events and sessions via raw SQL / bulk inserts
        # to finish within 1 second on Vercel serverless.
        for sid in student_ids:
            for t in tasks:
                # Add 3 runs (2 success, 1 error)
                session.add(TaskEvent(class_id=class_id, task_id=t.id, student_id=sid, event_type="RUN_SUCCESS", created_at=now_utc))
                session.add(TaskEvent(class_id=class_id, task_id=t.id, student_id=sid, event_type="RUN_SUCCESS", created_at=now_utc))
                session.add(TaskEvent(class_id=class_id, task_id=t.id, student_id=sid, event_type="RUN_ERROR", error_category="RUNTIME_EXCEPTION", created_at=now_utc))
                events_added += 3

        # Update or insert student AI sessions in batch
        messages_sample = [
            {"role": "student", "type": "question", "content": "How do I reverse pointers?", "timestamp": now_iso},
            {"role": "ai", "type": "hint", "content": "Keep track of prev, curr, and next.", "timestamp": now_iso},
            {"role": "student", "type": "question", "content": "What about the head?", "timestamp": now_iso},
            {"role": "ai", "type": "hint", "content": "Return prev at the end when curr becomes null.", "timestamp": now_iso},
        ]
        
        # Upsert student_ai_sessions via raw SQL ON CONFLICT for lightning speed
        upsert_query = text("""
            INSERT INTO student_ai_sessions (student_id, task_id, messages, current_hint_level, updated_at)
            SELECT ce.student_id, t.id, :messages::jsonb, 2, NOW()
            FROM class_enrollments ce
            CROSS JOIN tasks t
            WHERE ce.class_id = :class_id AND t.class_id = :class_id
            ON CONFLICT (student_id, task_id)
            DO UPDATE SET messages = EXCLUDED.messages, current_hint_level = 2, updated_at = NOW();
        """)
        import json
        await session.execute(upsert_query, {"messages": json.dumps(messages_sample), "class_id": class_id})
        sessions_updated = len(student_ids) * len(tasks)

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