from sqlalchemy import Float
from sqlalchemy.dialects.postgresql import JSONB

from app.models import TaskInitialNode


def test_task_initial_node_maps_data_position_and_task_order() -> None:
    table = TaskInitialNode.__table__

    assert {"task_id", "node_index"} == {
        column.name for column in table.primary_key.columns
    }
    assert isinstance(table.columns.node_data.type, JSONB)
    assert isinstance(table.columns.position_x.type, Float)
    assert isinstance(table.columns.position_y.type, Float)
    task_foreign_key = next(iter(table.columns.task_id.foreign_keys))
    assert task_foreign_key.target_fullname == "tasks.id"
    assert task_foreign_key.ondelete == "CASCADE"