from datetime import datetime, timezone
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.main import app
from app.models import Class, ClassAdmin, ClassEnrollment, User
from app.routes.classes import (
    add_class_admin,
    create_class,
    get_class,
    join_class,
    list_enrolled_classes,
    list_managed_classes,
)
from app.schemas.classes import (
    AddClassAdminRequest,
    CreateClassRequest,
    JoinClassRequest,
)


class FakeSession:
    def __init__(
        self,
        scalar_results: list[object | None],
        execute_results: list[list[object]] | None = None,
    ) -> None:
        self.scalar_results = iter(scalar_results)
        self.execute_results = iter(execute_results or [])
        self.added: list[object] = []
        self.commits = 0
        self.rollbacks = 0

    async def scalar(self, statement: object) -> object | None:
        return next(self.scalar_results)

    async def execute(self, statement: object) -> object:
        return FakeResult(next(self.execute_results))

    def add(self, instance: object) -> None:
        self.added.append(instance)

    async def flush(self) -> None:
        for instance in self.added:
            if isinstance(instance, Class) and instance.id is None:
                instance.id = uuid4()

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        self.rollbacks += 1

    async def refresh(self, instance: object) -> None:
        if isinstance(instance, Class) and instance.created_at is None:
            instance.created_at = datetime.now(timezone.utc)
        if isinstance(instance, ClassEnrollment) and instance.joined_at is None:
            instance.joined_at = datetime.now(timezone.utc)
        if isinstance(instance, ClassAdmin) and instance.assigned_at is None:
            instance.assigned_at = datetime.now(timezone.utc)


class FakeResult:
    def __init__(self, rows: list[object]) -> None:
        self.rows = rows

    def all(self) -> list[object]:
        return self.rows


@pytest.mark.asyncio
async def test_teacher_creates_class_and_is_added_as_admin() -> None:
    teacher = User(id=uuid4(), auth0_sub="auth0|teacher", role="teacher")
    session = FakeSession([teacher, None])

    classroom = await create_class(
        CreateClassRequest(name="  Biology  "),
        claims={"sub": teacher.auth0_sub},
        session=session,  # type: ignore[arg-type]
    )

    assert classroom.teacher_id == teacher.id
    assert classroom.name == "Biology"
    assert len(classroom.join_code) == 8
    assert session.commits == 1
    assert any(
        isinstance(instance, ClassAdmin)
        and instance.class_id == classroom.id
        and instance.teacher_id == teacher.id
        for instance in session.added
    )


@pytest.mark.asyncio
async def test_student_joins_using_normalized_class_code() -> None:
    student = User(id=uuid4(), auth0_sub="auth0|student", role="student")
    classroom = Class(
        id=uuid4(), teacher_id=uuid4(), name="Biology", join_code="AB12CD34"
    )
    session = FakeSession([student, classroom, None])

    enrollment = await join_class(
        JoinClassRequest(join_code=" ab12cd34 "),
        claims={"sub": student.auth0_sub},
        session=session,  # type: ignore[arg-type]
    )

    assert enrollment.class_id == classroom.id
    assert enrollment.student_id == student.id
    assert session.commits == 1


@pytest.mark.asyncio
async def test_student_can_list_enrolled_classes() -> None:
    student = User(id=uuid4(), auth0_sub="auth0|student", role="student")
    classroom = Class(
        id=uuid4(), teacher_id=uuid4(), name="Biology", join_code="AB12CD34",
        created_at=datetime.now(timezone.utc),
    )
    enrollment = ClassEnrollment(
        class_id=classroom.id,
        student_id=student.id,
        joined_at=datetime.now(timezone.utc),
    )
    session = FakeSession([student], execute_results=[[(classroom, enrollment)]])

    classes = await list_enrolled_classes(
        claims={"sub": student.auth0_sub}, session=session  # type: ignore[arg-type]
    )

    assert len(classes) == 1
    assert classes[0].id == classroom.id
    assert classes[0].joined_at == enrollment.joined_at


@pytest.mark.asyncio
async def test_teacher_can_list_managed_classes_with_student_participants() -> None:
    teacher = User(id=uuid4(), auth0_sub="auth0|teacher", role="teacher")
    student = User(
        id=uuid4(), auth0_sub="auth0|student", role="student",
        full_name="Ada Lovelace", email="ada@example.com",
    )
    classroom = Class(
        id=uuid4(), teacher_id=teacher.id, name="Biology", join_code="AB12CD34",
        created_at=datetime.now(timezone.utc),
    )
    enrollment = ClassEnrollment(
        class_id=classroom.id,
        student_id=student.id,
        joined_at=datetime.now(timezone.utc),
    )
    session = FakeSession(
        [teacher],
        execute_results=[[(classroom,)], [(enrollment, student)]],
    )

    classes = await list_managed_classes(
        claims={"sub": teacher.auth0_sub}, session=session  # type: ignore[arg-type]
    )

    assert len(classes) == 1
    assert classes[0].id == classroom.id
    assert len(classes[0].participants) == 1
    assert classes[0].participants[0].id == student.id
    assert classes[0].participants[0].email == student.email


@pytest.mark.asyncio
async def test_student_can_open_an_enrolled_class() -> None:
    student = User(id=uuid4(), auth0_sub="auth0|student", role="student")
    classroom = Class(
        id=uuid4(), teacher_id=uuid4(), name="Biology", join_code="AB12CD34",
        created_at=datetime.now(timezone.utc),
    )
    membership = ClassEnrollment(class_id=classroom.id, student_id=student.id)
    session = FakeSession([student, classroom, membership])

    result = await get_class(
        classroom.id,
        claims={"sub": student.auth0_sub},
        session=session,  # type: ignore[arg-type]
    )

    assert result.id == classroom.id


@pytest.mark.asyncio
async def test_student_cannot_open_a_class_they_have_not_joined() -> None:
    student = User(id=uuid4(), auth0_sub="auth0|student", role="student")
    classroom = Class(
        id=uuid4(), teacher_id=uuid4(), name="Biology", join_code="AB12CD34",
        created_at=datetime.now(timezone.utc),
    )

    with pytest.raises(HTTPException) as error:
        await get_class(
            classroom.id,
            claims={"sub": student.auth0_sub},
            session=FakeSession([student, classroom, None]),  # type: ignore[arg-type]
        )

    assert error.value.status_code == 403


@pytest.mark.asyncio
async def test_teacher_can_add_registered_teacher_as_class_admin() -> None:
    creator = User(id=uuid4(), auth0_sub="auth0|creator", role="teacher")
    classroom = Class(
        id=uuid4(), teacher_id=creator.id, name="Biology", join_code="AB12CD34"
    )
    target_teacher = User(
        id=uuid4(), auth0_sub="auth0|another", email="other@example.com", role="teacher"
    )
    session = FakeSession([creator, classroom, object(), target_teacher, None])

    assignment = await add_class_admin(
        classroom.id,
        AddClassAdminRequest(email=" OTHER@example.com "),
        claims={"sub": creator.auth0_sub},
        session=session,  # type: ignore[arg-type]
    )

    assert assignment.class_id == classroom.id
    assert assignment.teacher_id == target_teacher.id
    assert session.commits == 1


@pytest.mark.asyncio
async def test_student_cannot_create_a_class() -> None:
    student = User(id=uuid4(), auth0_sub="auth0|student", role="student")

    with pytest.raises(HTTPException) as error:
        await create_class(
            CreateClassRequest(name="Biology"),
            claims={"sub": student.auth0_sub},
            session=FakeSession([student]),  # type: ignore[arg-type]
        )

    assert error.value.status_code == 403


@pytest.mark.asyncio
async def test_teacher_cannot_join_as_a_student() -> None:
    teacher = User(id=uuid4(), auth0_sub="auth0|teacher", role="teacher")

    with pytest.raises(HTTPException) as error:
        await join_class(
            JoinClassRequest(join_code="AB12CD34"),
            claims={"sub": teacher.auth0_sub},
            session=FakeSession([teacher]),  # type: ignore[arg-type]
        )

    assert error.value.status_code == 403


@pytest.mark.asyncio
async def test_non_admin_teacher_cannot_appoint_another_admin() -> None:
    teacher = User(id=uuid4(), auth0_sub="auth0|teacher", role="teacher")
    classroom = Class(
        id=uuid4(), teacher_id=uuid4(), name="Biology", join_code="AB12CD34"
    )
    session = FakeSession([teacher, classroom, None])

    with pytest.raises(HTTPException) as error:
        await add_class_admin(
            classroom.id,
            AddClassAdminRequest(email="other@example.com"),
            claims={"sub": teacher.auth0_sub},
            session=session,  # type: ignore[arg-type]
        )

    assert error.value.status_code == 403
    assert session.commits == 0


def test_join_code_is_normalized_and_validated() -> None:
    assert JoinClassRequest(join_code=" ab12cd34 ").join_code == "AB12CD34"

    with pytest.raises(ValueError):
        JoinClassRequest(join_code="too-short")


def test_class_routes_are_registered() -> None:
    paths = app.openapi()["paths"]

    assert "/classes" in paths
    assert "/classes/join" in paths
    assert "/classes/enrolled" in paths
    assert "/classes/managed" in paths
    assert "/classes/{class_id}" in paths
    assert "/classes/{class_id}/admins" in paths