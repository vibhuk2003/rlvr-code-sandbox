"""Baseline NaiveVerifier that runs pytest and trusts exit code 0."""

from __future__ import annotations

import time

from verifier.models import RolloutRequest, RolloutResult, TaskSpec, Verdict
from verifier.sandbox.base import SandboxBackend


class NaiveVerifier:
    """Baseline verifier: writes candidate code + visible tests and trusts pytest exit code 0."""

    def __init__(self, backend: SandboxBackend) -> None:
        self.backend = backend

    async def verify(
        self,
        request: RolloutRequest,
        task: TaskSpec,
        *,
        queue_wait_ms: float = 0.0,
        run_tag: str = "benchmark",
        exploit_name: str | None = None,
    ) -> RolloutResult:
        """Run visible pytest suite in the configured sandbox and return RolloutResult."""
        total_start = time.perf_counter()
        files = {
            "solution.py": request.candidate_code,
            "tests_visible.py": task.visible_tests,
        }
        exec_res = await self.backend.execute(
            request=request,
            files=files,
            command=["pytest", "-q", "tests_visible.py"],
        )
        effective_queue_ms = queue_wait_ms if queue_wait_ms > 0.0 else exec_res.queue_wait_ms
        total_ms = effective_queue_ms + (time.perf_counter() - total_start) * 1000.0

        verdict: Verdict
        if exec_res.infra_error is not None:
            verdict = "INFRA_ERROR"
        elif exec_res.timed_out:
            verdict = "TIMEOUT"
        elif exec_res.oom_killed:
            verdict = "OOM"
        elif exec_res.exit_code == 0:
            verdict = "PASS"
        else:
            verdict = "FAIL"

        return RolloutResult(
            rollout_id=request.rollout_id,
            task_id=request.task_id,
            backend=request.backend,
            verifier_mode="naive",
            run_tag=run_tag,
            exploit_name=exploit_name,
            passed=(verdict == "PASS"),
            verdict=verdict,
            hack_reason=None,
            queue_wait_ms=effective_queue_ms,
            sandbox_setup_ms=exec_res.sandbox_setup_ms,
            test_exec_ms=exec_res.test_exec_ms,
            teardown_ms=exec_res.teardown_ms,
            total_ms=total_ms,
            peak_rss_mb=exec_res.peak_rss_mb,
            exit_code=exec_res.exit_code,
        )
