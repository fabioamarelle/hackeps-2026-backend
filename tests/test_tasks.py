import json
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.models import (
    Class,
    ClassAdmin,
    ClassEnrollment,
    StudentAISession,
    StudentTaskProgress,
    Task,
    TaskInitialNode,
    User,
)
from app.routes.tasks import (
    create_task,
    generate_hint_question,
    get_class_task,
    get_task_tutor_session,
    list_class_tasks,
    unlock_task_hint,
)
from app.schemas.tasks import CreateTaskRequest, HintAnswerRequest, HintQuestionRequest
from app.services.task_tutor import TutorGenerationError, generate_hint


class FakeResult:
    def __init__(self, rows: list[object]) -> None:
        self.rows = rows

    def all(self) -> list[object]:
        return self.rows

    def scalars(self) -> "FakeResult":
        return self


def make_user(role: str) -> User:
    return User(
        id=uuid4(),
        email="user@example.com",
        full_name="Test User",
        password_hash=None,
        role=role,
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

    async def scalar(self, statement: object) -> object | None:
        return next(self.scalar_results)

    async def execute(self, statement: object) -> FakeResult:
        return FakeResult(next(self.execute_results))

    def add(self, instance: object) -> None:
        self.added.append(instance)

    async def flush(self) -> None:
        for instance in self.added:
            if isinstance(instance, Task) and instance.id is None:
                instance.id = uuid4()

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        return None

    async def refresh(self, instance: object) -> None:
        if isinstance(instance, Task):
            instance.id = instance.id or uuid4()
            instance.created_at = instance.created_at or datetime.now(timezone.utc)


@pytest.mark.asyncio
async def test_first_student_task_open_records_start_time_only_once() -> None:
    student = make_user("student")
    class_id = uuid4()
    task = Task(
        id=uuid4(),
        class_id=class_id,
        title="Loops",
        description="Build a loop",
        theory="Loops repeat steps.",
        starter_graph={"nodes": [], "edges": []},
        test_cases=[],
        created_at=datetime(2026, 11, 1, tzinfo=timezone.utc),
    )
    membership = ClassEnrollment(class_id=class_id, student_id=student.id)
    first_session = FakeSession([student, task, membership, None])

    response = await get_class_task(
        class_id=class_id,
        task_id=task.id,
        claims={"sub": str(student.id)},
        session=first_session,  # type: ignore[arg-type]
    )

    assert response.id == task.id
    assert first_session.commits == 1
    progress = first_session.added[0]
    assert isinstance(progress, StudentTaskProgress)
    assert progress.started_at is not None

    original_started_at = datetime(2026, 10, 31, tzinfo=timezone.utc)
    existing_progress = StudentTaskProgress(
        student_id=student.id,
        task_id=task.id,
        started_at=original_started_at,
    )
    later_session = FakeSession([student, task, membership, existing_progress])

    await get_class_task(
        class_id=class_id,
        task_id=task.id,
        claims={"sub": str(student.id)},
        session=later_session,  # type: ignore[arg-type]
    )

    assert existing_progress.started_at == original_started_at
    assert later_session.commits == 0


class FakeChatCompletions:
    def __init__(self, responses: list[str]) -> None:
        self.responses = iter(responses)
        self.calls: list[dict[str, object]] = []

    async def create(self, **kwargs: object) -> object:
        self.calls.append(kwargs)
        content = next(self.responses)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=content))]
        )


def openai_request(responses: list[str]) -> tuple[SimpleNamespace, FakeChatCompletions]:
    completions = FakeChatCompletions(responses)
    client = SimpleNamespace(
        chat=SimpleNamespace(completions=completions)
    )
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(openai_client=client))), completions


@pytest.mark.asyncio
async def test_class_admin_creates_task_with_theory_and_due_date() -> None:
    teacher = make_user("teacher")
    classroom = Class(id=uuid4(), teacher_id=teacher.id, name="Biology", join_code="AB12CD34")
    due_date = datetime(2026, 12, 1, tzinfo=timezone.utc)
    session = FakeSession([teacher, classroom, ClassAdmin(class_id=classroom.id, teacher_id=teacher.id)])

    task = await create_task(
        classroom.id,
        CreateTaskRequest(
            title="Loops",
            description="Build a loop",
            theory="A loop repeats a set of steps.",
            starter_graph={
                "nodes": [
                    {
                        "id": "start-1",
                        "type": "start",
                        "x": 120,
                        "y": 80,
                        "label": "Start",
                    }
                ],
                "edges": [],
            },
            due_date=due_date,
        ),
        claims={"sub": str(teacher.id)},
        session=session,  # type: ignore[arg-type]
    )

    assert task.class_id == classroom.id
    assert task.title == "Loops"
    assert task.theory == "A loop repeats a set of steps."
    assert task.due_date == due_date
    initial_node = session.added[1]
    assert isinstance(initial_node, TaskInitialNode)
    assert initial_node.task_id == task.id
    assert initial_node.node_index == 0
    assert initial_node.node_id == "start-1"
    assert initial_node.node_type == "start"
    assert initial_node.node_data["label"] == "Start"
    assert initial_node.position_x == 120
    assert initial_node.position_y == 80
    assert session.commits == 1


@pytest.mark.asyncio
async def test_non_admin_teacher_cannot_create_task() -> None:
    teacher = make_user("teacher")
    classroom = Class(id=uuid4(), teacher_id=uuid4(), name="Biology", join_code="AB12CD34")

    with pytest.raises(HTTPException) as error:
        await create_task(
            classroom.id,
            CreateTaskRequest(title="Loops", description="Build a loop", theory="Loops repeat."),
            claims={"sub": str(teacher.id)},
            session=FakeSession([teacher, classroom, None]),  # type: ignore[arg-type]
        )

    assert error.value.status_code == 403


@pytest.mark.asyncio
async def test_enrolled_student_can_list_class_tasks() -> None:
    student = make_user("student")
    classroom = Class(id=uuid4(), teacher_id=uuid4(), name="Biology", join_code="AB12CD34")
    task = Task(
        id=uuid4(),
        class_id=classroom.id,
        title="Loops",
        description="Build a loop",
        theory="Loops repeat.",
        starter_graph={"nodes": [], "edges": []},
        test_cases=[{"expected_output": "secret"}],
        reference_graph={"solution": "secret"},
        created_at=datetime.now(timezone.utc),
    )
    session = FakeSession(
        [student, classroom, ClassEnrollment(class_id=classroom.id, student_id=student.id)],
        execute_results=[[(task,)], []],
    )

    tasks = await list_class_tasks(
        classroom.id,
        claims={"sub": str(student.id)},
        session=session,  # type: ignore[arg-type]
    )

    assert len(tasks) == 1
    assert tasks[0].id == task.id
    assert tasks[0].test_cases == [{"expected_output": "secret"}]
    assert not hasattr(tasks[0], "reference_graph")


@pytest.mark.asyncio
async def test_non_member_cannot_list_class_tasks() -> None:
    student = make_user("student")
    classroom = Class(id=uuid4(), teacher_id=uuid4(), name="Biology", join_code="AB12CD34")

    with pytest.raises(HTTPException) as error:
        await list_class_tasks(
            classroom.id,
            claims={"sub": str(student.id)},
            session=FakeSession([student, classroom, None]),  # type: ignore[arg-type]
        )

    assert error.value.status_code == 403


@pytest.mark.asyncio
async def test_student_must_answer_ai_question_before_receiving_hint() -> None:
    student = make_user("student")
    task = Task(
        id=uuid4(),
        class_id=uuid4(),
        title="Loops",
        description="Build a loop",
        theory="Loops repeat.",
    )
    membership = ClassEnrollment(class_id=task.class_id, student_id=student.id)
    graph_snapshot = {"nodes": [{"id": "n1", "type": "repeat"}], "edges": []}
    request, completions = openai_request(["What should change on each pass?"])
    question_session = FakeSession([student, task, membership, None])

    question = await generate_hint_question(
        task.id,
        HintQuestionRequest(graph_snapshot=graph_snapshot),
        request=request,  # type: ignore[arg-type]
        claims={"sub": str(student.id)},
        session=question_session,  # type: ignore[arg-type]
    )

    assert "change" in question.question
    ai_session = next(item for item in question_session.added if isinstance(item, StudentAISession))
    assert ai_session.messages[-1]["type"] == "question"

    hint_request, hint_completions = openai_request(["Check the value that changes inside the loop."])
    answer_session = FakeSession(
        [student, task, membership, ai_session]
    )
    hint = await unlock_task_hint(
        task.id,
        HintAnswerRequest(answer="It should move to the next item.", graph_snapshot=graph_snapshot),
        request=hint_request,  # type: ignore[arg-type]
        claims={"sub": str(student.id)},
        session=answer_session,  # type: ignore[arg-type]
    )

    assert "Check" in hint.hint
    assert hint.hint_count == 1
    assert [message["type"] for message in ai_session.messages] == ["question", "answer", "hint"]
    assert len(completions.calls) == len(hint_completions.calls) == 1


def test_tutor_requests_require_a_nonempty_student_graph() -> None:
    with pytest.raises(ValidationError):
        HintQuestionRequest()

    with pytest.raises(ValidationError):
        HintQuestionRequest(graph_snapshot={"nodes": [], "edges": []})

    with pytest.raises(ValidationError):
        HintAnswerRequest(answer="I think I know.", graph_snapshot={"nodes": [], "edges": []})


def test_task_starter_graph_requires_object_nodes_and_finite_coordinates() -> None:
    base_payload = {
        "title": "Loops",
        "description": "Build a loop",
        "theory": "Loops repeat.",
    }
    with pytest.raises(ValidationError):
        CreateTaskRequest(**base_payload, starter_graph={"nodes": ["not-a-node"]})

    with pytest.raises(ValidationError):
        CreateTaskRequest(
            **base_payload,
            starter_graph={"nodes": [{"id": "start", "x": "left", "y": 10}]},
        )


@pytest.mark.asyncio
async def test_student_must_refresh_question_when_graph_changed() -> None:
    student = make_user("student")
    task = Task(
        id=uuid4(),
        class_id=uuid4(),
        title="Loops",
        description="Build a loop",
        theory="Loops repeat.",
    )
    membership = ClassEnrollment(class_id=task.class_id, student_id=student.id)
    original_graph = {"nodes": [{"id": "n1", "type": "repeat"}], "edges": []}
    changed_graph = {"nodes": [{"id": "n1", "type": "repeat"}, {"id": "n2", "type": "output"}], "edges": []}
    ai_session = StudentAISession(
        student_id=student.id,
        task_id=task.id,
        messages=[
            {
                "role": "ai",
                "type": "question",
                "content": "What does the repeat node do?",
                "graph_snapshot": original_graph,
            }
        ],
        current_hint_level=0,
    )
    request, completions = openai_request(["Check the role of each node in your current graph."])

    with pytest.raises(HTTPException) as error:
        await unlock_task_hint(
            task.id,
            HintAnswerRequest(answer="It repeats an action.", graph_snapshot=changed_graph),
            request=request,  # type: ignore[arg-type]
            claims={"sub": str(student.id)},
            session=FakeSession([student, task, membership, ai_session]),  # type: ignore[arg-type]
        )

    assert error.value.status_code == 409
    assert completions.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "unsafe_response",
    [
        "The answer is 42.",
        "La solución es conectar el nodo repeat con output.",
        "The correct answer is 42.",
        "Connect the repeat node to the output node.",
        "```python\ncount = count + 1\n```",
    ],
)
async def test_tutor_rejects_direct_answers_and_code(unsafe_response: str) -> None:
    request, _ = openai_request([unsafe_response])
    task = SimpleNamespace(
        title="Loops",
        description="Build a loop",
        theory="Loops repeat.",
        concept_tag="loops",
    )

    with pytest.raises(TutorGenerationError):
        await generate_hint(
            request.app.state.openai_client,
            model="test-model",
            task=task,
            question="What does the repeat node do?",
            answer="It repeats an action.",
            graph_snapshot={"nodes": [{"id": "n1", "type": "repeat"}], "edges": []},
            error_context=None,
            history=[],
        )


@pytest.mark.asyncio
async def test_tutor_limits_output_and_sends_only_compact_recent_history() -> None:
    request, completions = openai_request(["Check the role of each node in your graph."])
    task = SimpleNamespace(
        title="Loops",
        description="Build a loop",
        theory="Loops repeat.",
        concept_tag="loops",
    )
    history = [
        {
            "role": "ai" if index % 2 == 0 else "student",
            "type": "question" if index % 2 == 0 else "answer",
            "content": f"message-{index}-" + ("x" * 600),
            "graph_snapshot": {"large_old_graph": "must not be resent"},
            "timestamp": "2026-01-01T00:00:00+00:00",
        }
        for index in range(8)
    ]

    await generate_hint(
        request.app.state.openai_client,
        model="test-model",
        task=task,
        question="What does the repeat node do?",
        answer="It repeats an action.",
        graph_snapshot={"nodes": [{"id": "n1", "type": "repeat"}], "edges": []},
        error_context=None,
        history=history,
    )

    call = completions.calls[0]
    context = json.loads(call["messages"][1]["content"])
    assert call["max_tokens"] == 120
    assert call["temperature"] == 0.3
    assert len(context["recent_tutor_history"]) == 4
    assert all(set(message) == {"role", "type", "content"} for message in context["recent_tutor_history"])
    assert all(len(message["content"]) <= 400 for message in context["recent_tutor_history"])
    assert "must not be resent" not in call["messages"][1]["content"]


@pytest.mark.asyncio
async def test_hint_cannot_be_unlocked_before_question() -> None:
    student = make_user("student")
    task = Task(id=uuid4(), class_id=uuid4(), title="Loops", description="Build a loop", theory="Loops repeat.")
    membership = ClassEnrollment(class_id=task.class_id, student_id=student.id)
    ai_session = StudentAISession(student_id=student.id, task_id=task.id, messages=[])
    request, completions = openai_request(["This should not be called"])

    with pytest.raises(HTTPException) as error:
        await unlock_task_hint(
            task.id,
            HintAnswerRequest(
                answer="I think I know.",
                graph_snapshot={"nodes": [{"id": "n1", "type": "repeat"}], "edges": []},
            ),
            request=request,  # type: ignore[arg-type]
            claims={"sub": str(student.id)},
            session=FakeSession([student, task, membership, ai_session]),  # type: ignore[arg-type]
        )

    assert error.value.status_code == 409
    assert completions.calls == []


@pytest.mark.asyncio
async def test_student_cannot_request_another_question_before_answering() -> None:
    student = make_user("student")
    task = Task(
        id=uuid4(),
        class_id=uuid4(),
        title="Loops",
        description="Build a loop",
        theory="Loops repeat.",
    )
    membership = ClassEnrollment(class_id=task.class_id, student_id=student.id)
    ai_session = StudentAISession(
        student_id=student.id,
        task_id=task.id,
        messages=[
            {
                "role": "ai",
                "type": "question",
                "content": "Why?",
                "graph_snapshot": {"nodes": [{"id": "n1", "type": "repeat"}], "edges": []},
                "error_context": None,
            }
        ],
        current_hint_level=0,
    )
    request, completions = openai_request(["This should not be called"])

    with pytest.raises(HTTPException) as error:
        await generate_hint_question(
            task.id,
            HintQuestionRequest(
                graph_snapshot={"nodes": [{"id": "n1", "type": "repeat"}], "edges": []}
            ),
            request=request,  # type: ignore[arg-type]
            claims={"sub": str(student.id)},
            session=FakeSession([student, task, membership, ai_session]),  # type: ignore[arg-type]
        )

    assert error.value.status_code == 409
    assert completions.calls == []


@pytest.mark.asyncio
async def test_changed_graph_allows_requesting_a_fresh_question() -> None:
    student = make_user("student")
    task = Task(
        id=uuid4(),
        class_id=uuid4(),
        title="Loops",
        description="Build a loop",
        theory="Loops repeat.",
    )
    membership = ClassEnrollment(class_id=task.class_id, student_id=student.id)
    old_graph = {"nodes": [{"id": "n1", "type": "repeat"}], "edges": []}
    new_graph = {"nodes": [{"id": "n1", "type": "repeat"}, {"id": "n2", "type": "output"}], "edges": []}
    ai_session = StudentAISession(
        student_id=student.id,
        task_id=task.id,
        messages=[
            {
                "role": "ai",
                "type": "question",
                "content": "What does the repeat node do?",
                "graph_snapshot": old_graph,
                "error_context": None,
            }
        ],
        current_hint_level=0,
    )
    request, completions = openai_request(["How does the output node relate to the task goal?"])

    question = await generate_hint_question(
        task.id,
        HintQuestionRequest(graph_snapshot=new_graph),
        request=request,  # type: ignore[arg-type]
        claims={"sub": str(student.id)},
        session=FakeSession([student, task, membership, ai_session]),  # type: ignore[arg-type]
    )

    assert question.question.startswith("How")
    assert ai_session.messages[-1]["graph_snapshot"] == new_graph
    assert len(completions.calls) == 1


def test_task_and_tutoring_routes_are_in_openapi() -> None:
    from app.main import app

    paths = app.openapi()["paths"]
    assert "/classes/{class_id}/tasks" in paths
    assert "/tasks/{task_id}/hints/question" in paths
    assert "/tasks/{task_id}/hints/unlock" in paths
    assert "/tasks/{task_id}/tutor-session" in paths