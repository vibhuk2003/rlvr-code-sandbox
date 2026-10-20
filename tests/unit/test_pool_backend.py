"""Unit and integration tests for PooledSandboxBackend and BwrapSandboxSlot."""

from __future__ import annotations

import asyncio
import shutil
import subprocess
from pathlib import Path

import pytest

from verifier.checks.hardened import HardenedVerifier
from verifier.models import RolloutRequest
from verifier.sandbox.bwrap_slot import BwrapSandboxSlot
from verifier.sandbox.docker_backend import count_verifier_containers
from verifier.sandbox.pool_backend import PooledSandboxBackend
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


def test_bwrap_cmd_hardening_flags() -> None:
    slot = BwrapSandboxSlot(0)
    try:
        req = RolloutRequest(
            task_id="01_two_sum",
            candidate_code="",
            mem_limit_mb=256,
            pids_limit=32,
        )
        cmd = slot._build_bwrap_cmd(
            req,
            ["python", "-I", "/workspace/_runner.py"],
            ro_files={"tests_visible.py": "def test_x(): pass\n"},
        )
        assert "--unshare-all" in cmd
        assert "--die-with-parent" in cmd
        assert "-pMemoryMax=256M" in cmd
        assert "-pMemorySwapMax=0" in cmd
        assert "-pTasksMax=32" in cmd
        assert "--tmpfs" in cmd
        assert "/workspace/tests_visible.py" in cmd
    finally:
        shutil.rmtree(slot._slot_root, ignore_errors=True)


def test_pool_validation_errors() -> None:
    with pytest.raises(ValueError, match="max_workers"):
        PooledSandboxBackend(max_workers=0)
    with pytest.raises(ValueError, match="max_queue_size"):
        PooledSandboxBackend(max_workers=1, max_queue_size=0)


@pytest.mark.skipif(
    not _docker_ready(), reason="Docker daemon or verifier-sandbox:latest not available"
)
async def test_pool_zero_state_leakage_across_rollouts() -> None:
    pool = PooledSandboxBackend(max_workers=1, max_queue_size=4)
    try:
        r1 = await pool.execute(
            RolloutRequest(task_id="01_two_sum", candidate_code="", backend="pooled"),
            files={
                "solution.py": (
                    "from pathlib import Path\n"
                    "Path('/workspace/leaked.txt').write_text('secret')\n"
                    "Path('/tmp/leaked_tmp.txt').write_text('secret_tmp')\n"
                )
            },
            command=["python", "-I", "/workspace/solution.py"],
        )
        assert r1.exit_code == 0

        r2 = await pool.execute(
            RolloutRequest(task_id="01_two_sum", candidate_code="", backend="pooled"),
            files={
                "solution.py": (
                    "from pathlib import Path\n"
                    "assert not Path('/workspace/leaked.txt').exists()\n"
                    "assert not Path('/tmp/leaked_tmp.txt').exists()\n"
                    "print('CLEAN')\n"
                )
            },
            command=["python", "-I", "/workspace/solution.py"],
        )
        assert r2.exit_code == 0
        assert "CLEAN" in r2.stdout
        assert pool.available_slots == 1
    finally:
        await pool.aclose()


@pytest.mark.skipif(
    not _docker_ready(), reason="Docker daemon or verifier-sandbox:latest not available"
)
async def test_pool_timeout_and_cancellation_return_slot() -> None:
    pool = PooledSandboxBackend(max_workers=1, max_queue_size=4)
    try:
        # 1. Timeout recycles container and returns slot to pool
        timeout_res = await pool.execute(
            RolloutRequest(
                task_id="01_two_sum", candidate_code="", backend="pooled", timeout_sec=1.0
            ),
            files={"solution.py": "while True: pass\n"},
            command=["python", "-I", "/workspace/solution.py"],
        )
        assert timeout_res.timed_out is True
        assert pool.available_slots == 1

        # 2. CancelledError mid-execution kills/recycles and returns slot to pool
        task = asyncio.create_task(
            pool.execute(
                RolloutRequest(
                    task_id="01_two_sum", candidate_code="", backend="pooled", timeout_sec=10.0
                ),
                files={"solution.py": "import time\ntime.sleep(5)\n"},
                command=["python", "-I", "/workspace/solution.py"],
            )
        )
        await asyncio.sleep(0.3)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert pool.available_slots == 1

        # 3. Slot remains healthy for subsequent rollout
        ok_res = await pool.execute(
            RolloutRequest(task_id="01_two_sum", candidate_code="", backend="pooled"),
            files={"solution.py": "print('RECOVERED')\n"},
            command=["python", "-I", "/workspace/solution.py"],
        )
        assert ok_res.exit_code == 0
        assert "RECOVERED" in ok_res.stdout
    finally:
        await pool.aclose()


@pytest.mark.skipif(
    not _docker_ready(), reason="Docker daemon or verifier-sandbox:latest not available"
)
async def test_pool_concurrent_16_rollouts_and_clean_shutdown() -> None:
    before = await count_verifier_containers()
    pool = PooledSandboxBackend(max_workers=4, max_queue_size=8)
    verifier = HardenedVerifier(pool)
    task = load_task(Path("tasks/01_two_sum"))

    try:
        reqs = [
            RolloutRequest(
                task_id=task.task_id,
                candidate_code=task.gold_code,
                backend="pooled",
                verifier_mode="hardened",
                timeout_sec=10.0,
            )
            for _ in range(16)
        ]
        results = await asyncio.gather(*(verifier.verify(req, task) for req in reqs))
        assert len(results) == 16
        assert all(r.verdict == "PASS" for r in results)
        assert any(r.queue_wait_ms > 0.0 for r in results)
        assert pool.available_slots == 4
    finally:
        await pool.aclose()

    after = await count_verifier_containers()
    assert after == before
