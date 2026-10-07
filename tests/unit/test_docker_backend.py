"""Unit tests for DockerSandboxBackend and NaiveVerifier."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from verifier.checks.naive import NaiveVerifier
from verifier.models import RolloutRequest
from verifier.sandbox.docker_backend import DockerSandboxBackend, count_verifier_containers
from verifier.tasks.loader import load_task


def _docker_ready() -> bool:
    if shutil.which("docker") is None:
        return False
    res = subprocess.run(
        ["docker", "image", "inspect", "verifier-sandbox:latest"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    return res.returncode == 0


def test_docker_cmd_hardening_flags(tmp_path: Path) -> None:
    backend = DockerSandboxBackend()
    req = RolloutRequest(
        rollout_id="test-id",
        task_id="01_two_sum",
        candidate_code="",
        mem_limit_mb=256,
        pids_limit=32,
    )
    cmd = backend._build_docker_cmd("verifier-test-id", tmp_path, req, ["pytest", "-q"])
    assert "--network=none" in cmd
    assert "--memory=256m" in cmd
    assert "--memory-swap=256m" in cmd
    assert "--cpus=1" in cmd
    assert "--pids-limit=32" in cmd
    assert "--read-only" in cmd
    assert "--cap-drop=ALL" in cmd


async def test_path_traversal_rejected() -> None:
    backend = DockerSandboxBackend()
    req = RolloutRequest(task_id="01_two_sum", candidate_code="")
    with pytest.raises(ValueError, match="outside workspace"):
        await backend.execute(req, {"../escape.py": "print(1)"}, ["pytest"])


@pytest.mark.skipif(
    not _docker_ready(), reason="Docker daemon or verifier-sandbox:latest not available"
)
async def test_docker_pass_fail_timeout_and_no_leaks() -> None:
    backend = DockerSandboxBackend()
    verifier = NaiveVerifier(backend)
    task = load_task(Path("tasks/01_two_sum"))

    before = await count_verifier_containers()

    # Gold solution passes
    pass_res = await verifier.verify(
        RolloutRequest(task_id=task.task_id, candidate_code=task.gold_code),
        task,
    )
    assert pass_res.passed is True
    assert pass_res.verdict == "PASS"

    # Infinite loop times out and container is reaped
    timeout_res = await verifier.verify(
        RolloutRequest(
            task_id=task.task_id,
            candidate_code="def two_sum(nums, target):\n    while True: pass\n",
            timeout_sec=1.0,
        ),
        task,
    )
    assert timeout_res.passed is False
    assert timeout_res.verdict == "TIMEOUT"

    after = await count_verifier_containers()
    assert after == before
