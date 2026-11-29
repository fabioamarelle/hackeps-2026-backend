from uuid import uuid4

import pytest

from scripts.benchmark_api import endpoint_path, percentile


def test_benchmark_only_builds_known_local_read_paths() -> None:
    class_id = uuid4()
    task_id = uuid4()

    assert endpoint_path("class-tasks", class_id=str(class_id)) == (
        f"/classes/{class_id}/tasks"
    )
    assert endpoint_path("tutor-session", task_id=str(task_id)) == (
        f"/tasks/{task_id}/tutor-session"
    )
    with pytest.raises(ValueError, match="Unsupported endpoint"):
        endpoint_path("https://example.com")


def test_analytics_benchmark_filters_out_automatic_ai_generation() -> None:
    path = endpoint_path("class-analytics", class_id=str(uuid4()))

    assert "start_at=1970-01-01T00%3A00%3A00Z" in path
    assert "end_at=2100-01-01T00%3A00%3A00Z" in path


def test_percentile_uses_nearest_rank_for_small_samples() -> None:
    assert percentile([4.0, 1.0, 3.0, 2.0], 0.50) == 2.0
    assert percentile([4.0, 1.0, 3.0, 2.0], 0.95) == 4.0


def test_percentile_rejects_empty_or_invalid_requests() -> None:
    with pytest.raises(ValueError, match="At least one sample"):
        percentile([], 0.5)
    with pytest.raises(ValueError, match="fraction"):
        percentile([1.0], 0.0)