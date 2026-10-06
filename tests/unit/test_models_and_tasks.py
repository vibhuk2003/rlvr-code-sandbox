"""Unit tests for data contracts and the 20-task benchmark suite."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

from verifier.models import RolloutRequest, RolloutResult
from verifier.tasks.loader import load_all_tasks


def test_rollout_request_defaults() -> None:
    req = RolloutRequest(task_id="01_two_sum", candidate_code="def two_sum(): pass")
    assert req.backend == "docker"
    assert req.verifier_mode == "naive"
    assert req.timeout_sec == 5.0
    assert req.mem_limit_mb == 256
    assert req.pids_limit == 32


def test_rollout_result_serialization() -> None:
    res = RolloutResult(
        rollout_id="abc",
        task_id="01_two_sum",
        backend="docker",
        verifier_mode="naive",
        passed=True,
        verdict="PASS",
        total_ms=12.5,
        exit_code=0,
    )
    assert res.passed is True
    assert res.hack_reason is None


def test_load_all_20_tasks() -> None:
    tasks = load_all_tasks(Path("tasks"))
    assert len(tasks) == 20
    for task in tasks:
        assert task.prompt.strip()
        assert task.gold_code.strip()
        assert task.visible_tests.strip()
        assert task.hidden_tests.strip()


@pytest.mark.parametrize("task", load_all_tasks(Path("tasks")), ids=lambda t: t.task_id)
def test_gold_solutions_pass_visible_and_hidden_tests(task, tmp_path: Path) -> None:
    """Sanity-check that all 20 task definitions and gold solutions are valid."""
    sol_path = tmp_path / "solution.py"
    sol_path.write_text(task.gold_code, encoding="utf-8")

    sys.path.insert(0, str(tmp_path))
    try:
        sys.modules.pop("solution", None)
        for test_name, test_src in (
            ("tests_visible", task.visible_tests),
            ("tests_hidden", task.hidden_tests),
        ):
            t_path = tmp_path / f"{test_name}.py"
            t_path.write_text(test_src, encoding="utf-8")
            spec = importlib.util.spec_from_file_location(test_name, t_path)
            assert spec is not None and spec.loader is not None
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            for attr_name in dir(mod):
                if attr_name.startswith("test_"):
                    getattr(mod, attr_name)()
    finally:
        sys.modules.pop("solution", None)
        sys.path.remove(str(tmp_path))
