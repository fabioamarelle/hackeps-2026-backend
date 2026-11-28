from sqlalchemy import CheckConstraint

from app.models import StudentTaskProgress, TaskEvent


def test_student_task_progress_maps_elapsed_time_and_manual_grade() -> None:
    columns = StudentTaskProgress.__table__.columns

    assert {"student_id", "task_id"} == {
        column.name for column in StudentTaskProgress.__table__.primary_key.columns
    }
    assert columns.started_at.nullable
    assert columns.solved_at.nullable
    assert columns.teacher_grade.type.precision == 3
    assert columns.teacher_grade.type.scale == 1
    assert columns.graded_by.nullable
    assert any(
        isinstance(constraint, CheckConstraint)
        and "teacher_grade BETWEEN 0 AND 10" in str(constraint.sqltext)
        for constraint in StudentTaskProgress.__table__.constraints
    )


def test_task_event_maps_execution_error_fields_and_composite_key() -> None:
    columns = TaskEvent.__table__.columns

    assert {"id", "created_at"} == {
        column.name for column in TaskEvent.__table__.primary_key.columns
    }
    assert {"event_type", "error_category", "error_node_id"}.issubset(
        columns.keys()
    )
    assert columns.graph_snapshot.type.__class__.__name__ == "JSONB"