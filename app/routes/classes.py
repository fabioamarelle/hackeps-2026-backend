import secrets
import string
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_claims
from app.database import get_session
from app.models import Class, ClassAdmin, ClassEnrollment, User
from app.schemas.classes import (
    AddClassAdminRequest,
    ClassAdminResponse,
    ClassDetailResponse,
    ClassEnrollmentResponse,
    ClassParticipantResponse,
    ClassResponse,
    CreateClassRequest,
    EnrolledClassResponse,
    JoinClassRequest,
    ManagedClassResponse,
)

router = APIRouter(prefix="/classes", tags=["classes"])
JOIN_CODE_ALPHABET = string.ascii_uppercase + string.digits


async def _get_current_user(
    claims: dict[str, Any], session: AsyncSession
) -> User:
    user = await session.scalar(select(User).where(User.auth0_sub == claims["sub"]))
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No profile found; complete signup first",
        )
    return user


def _require_role(user: User, role: str) -> None:
    if user.role != role:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Only {role}s can perform this action",
        )


async def _new_join_code(session: AsyncSession) -> str:
    for _ in range(10):
        join_code = "".join(secrets.choice(JOIN_CODE_ALPHABET) for _ in range(8))
        existing_class_id = await session.scalar(
            select(Class.id).where(Class.join_code == join_code)
        )
        if existing_class_id is None:
            return join_code
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Could not generate a unique class code; retry the request",
    )


@router.post(
    "",
    response_model=ClassResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_class(
    payload: CreateClassRequest,
    claims: dict[str, Any] = Depends(get_current_claims),
    session: AsyncSession = Depends(get_session),
) -> Class:
    teacher = await _get_current_user(claims, session)
    _require_role(teacher, "teacher")

    classroom = Class(
        teacher_id=teacher.id,
        name=payload.name,
        join_code=await _new_join_code(session),
    )
    session.add(classroom)
    try:
        await session.flush()
        session.add(ClassAdmin(class_id=classroom.id, teacher_id=teacher.id))
        await session.commit()
    except IntegrityError as error:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Class creation conflicted with existing data; retry the request",
        ) from error
    await session.refresh(classroom)
    return classroom


@router.post(
    "/join",
    response_model=ClassEnrollmentResponse,
    status_code=status.HTTP_201_CREATED,
)
async def join_class(
    payload: JoinClassRequest,
    claims: dict[str, Any] = Depends(get_current_claims),
    session: AsyncSession = Depends(get_session),
) -> ClassEnrollment:
    student = await _get_current_user(claims, session)
    _require_role(student, "student")

    classroom = await session.scalar(
        select(Class).where(Class.join_code == payload.join_code)
    )
    if classroom is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Invalid class code"
        )

    enrollment = await session.scalar(
        select(ClassEnrollment).where(
            ClassEnrollment.class_id == classroom.id,
            ClassEnrollment.student_id == student.id,
        )
    )
    if enrollment is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="You are already enrolled in this class",
        )

    enrollment = ClassEnrollment(class_id=classroom.id, student_id=student.id)
    session.add(enrollment)
    try:
        await session.commit()
    except IntegrityError as error:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Enrollment already exists; refresh your class list",
        ) from error
    await session.refresh(enrollment)
    return enrollment


@router.get("/enrolled", response_model=list[EnrolledClassResponse])
async def list_enrolled_classes(
    claims: dict[str, Any] = Depends(get_current_claims),
    session: AsyncSession = Depends(get_session),
) -> list[EnrolledClassResponse]:
    student = await _get_current_user(claims, session)
    _require_role(student, "student")

    result = await session.execute(
        select(Class, ClassEnrollment)
        .join(ClassEnrollment, ClassEnrollment.class_id == Class.id)
        .where(ClassEnrollment.student_id == student.id)
        .order_by(ClassEnrollment.joined_at.desc())
    )
    return [
        EnrolledClassResponse(
            id=classroom.id,
            teacher_id=classroom.teacher_id,
            name=classroom.name,
            created_at=classroom.created_at,
            joined_at=enrollment.joined_at,
        )
        for classroom, enrollment in result.all()
    ]


@router.get("/managed", response_model=list[ManagedClassResponse])
async def list_managed_classes(
    claims: dict[str, Any] = Depends(get_current_claims),
    session: AsyncSession = Depends(get_session),
) -> list[ManagedClassResponse]:
    teacher = await _get_current_user(claims, session)
    _require_role(teacher, "teacher")

    result = await session.execute(
        select(Class)
        .join(ClassAdmin, ClassAdmin.class_id == Class.id)
        .where(ClassAdmin.teacher_id == teacher.id)
        .order_by(Class.created_at.desc())
    )
    classrooms = [row[0] for row in result.all()]
    if not classrooms:
        return []

    class_ids = [classroom.id for classroom in classrooms]
    participants_result = await session.execute(
        select(ClassEnrollment, User)
        .join(User, User.id == ClassEnrollment.student_id)
        .where(ClassEnrollment.class_id.in_(class_ids))
        .order_by(ClassEnrollment.joined_at, User.full_name)
    )
    participants_by_class: dict[UUID, list[ClassParticipantResponse]] = {
        class_id: [] for class_id in class_ids
    }
    for enrollment, student in participants_result.all():
        participants_by_class[enrollment.class_id].append(
            ClassParticipantResponse(
                id=student.id,
                full_name=student.full_name,
                email=student.email,
                avatar_url=student.avatar_url,
                joined_at=enrollment.joined_at,
            )
        )

    return [
        ManagedClassResponse(
            id=classroom.id,
            teacher_id=classroom.teacher_id,
            name=classroom.name,
            join_code=classroom.join_code,
            created_at=classroom.created_at,
            participants=participants_by_class[classroom.id],
        )
        for classroom in classrooms
    ]


@router.get("/{class_id}", response_model=ClassDetailResponse)
async def get_class(
    class_id: UUID,
    claims: dict[str, Any] = Depends(get_current_claims),
    session: AsyncSession = Depends(get_session),
) -> ClassDetailResponse:
    user = await _get_current_user(claims, session)
    classroom = await session.scalar(select(Class).where(Class.id == class_id))
    if classroom is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Class not found"
        )

    if user.role == "student":
        membership = await session.scalar(
            select(ClassEnrollment).where(
                ClassEnrollment.class_id == class_id,
                ClassEnrollment.student_id == user.id,
            )
        )
    elif user.role == "teacher":
        membership = await session.scalar(
            select(ClassAdmin).where(
                ClassAdmin.class_id == class_id,
                ClassAdmin.teacher_id == user.id,
            )
        )
    else:
        membership = None

    if membership is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not a member or admin of this class",
        )

    return ClassDetailResponse(
        id=classroom.id,
        teacher_id=classroom.teacher_id,
        name=classroom.name,
        created_at=classroom.created_at,
    )


@router.post(
    "/{class_id}/admins",
    response_model=ClassAdminResponse,
    status_code=status.HTTP_201_CREATED,
)
async def add_class_admin(
    class_id: UUID,
    payload: AddClassAdminRequest,
    claims: dict[str, Any] = Depends(get_current_claims),
    session: AsyncSession = Depends(get_session),
) -> ClassAdmin:
    current_teacher = await _get_current_user(claims, session)
    _require_role(current_teacher, "teacher")

    classroom = await session.scalar(select(Class).where(Class.id == class_id))
    if classroom is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Class not found"
        )

    current_admin = await session.scalar(
        select(ClassAdmin).where(
            ClassAdmin.class_id == class_id,
            ClassAdmin.teacher_id == current_teacher.id,
        )
    )
    if current_admin is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only a class admin can appoint another teacher",
        )

    new_teacher = await session.scalar(
        select(User).where(func.lower(User.email) == payload.email)
    )
    if new_teacher is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No registered teacher found with this email",
        )
    _require_role(new_teacher, "teacher")

    existing_assignment = await session.scalar(
        select(ClassAdmin).where(
            ClassAdmin.class_id == class_id,
            ClassAdmin.teacher_id == new_teacher.id,
        )
    )
    if existing_assignment is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This teacher is already a class admin",
        )

    assignment = ClassAdmin(class_id=class_id, teacher_id=new_teacher.id)
    session.add(assignment)
    try:
        await session.commit()
    except IntegrityError as error:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This teacher is already a class admin",
        ) from error
    await session.refresh(assignment)
    return assignment