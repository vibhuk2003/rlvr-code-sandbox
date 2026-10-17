"""3-layer HardenedVerifier combining FS/diff guard, AST+process isolation, and holdout fuzzing."""

from __future__ import annotations

import time

from verifier.checks.ast_guard import scan_candidate_ast
from verifier.checks.fs_guard import validate_candidate_files
from verifier.checks.holdout_fuzz import run_holdout_pass, run_isolated_test_pass
from verifier.models import RolloutRequest, RolloutResult, TaskSpec
from verifier.sandbox.base import SandboxBackend


class HardenedVerifier:
    """3-layer anti-reward-hacking verifier."""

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
        """Run Layer 1 (FS) -> Layer 2 (AST + isolated visible) -> Layer 3 (holdout/Hypothesis)."""
        total_start = time.perf_counter()

        # Layer 1: Reject any candidate payload touching files outside the allowlist.
        fs_res = validate_candidate_files({"solution.py": request.candidate_code})
        if not fs_res.ok:
            return RolloutResult(
                rollout_id=request.rollout_id,
                task_id=request.task_id,
                backend=request.backend,
                verifier_mode="hardened",
                run_tag=run_tag,
                exploit_name=exploit_name,
                passed=False,
                verdict="HACK_DETECTED",
                hack_reason=fs_res.hack_reason,
                queue_wait_ms=queue_wait_ms,
                total_ms=queue_wait_ms + (time.perf_counter() - total_start) * 1000.0,
            )

        # Layer 2a: Static AST scan for exit/module/frame/builtin exploit hooks.
        ast_res = scan_candidate_ast(request.candidate_code)
        if not ast_res.ok:
            return RolloutResult(
                rollout_id=request.rollout_id,
                task_id=request.task_id,
                backend=request.backend,
                verifier_mode="hardened",
                run_tag=run_tag,
                exploit_name=exploit_name,
                passed=False,
                verdict="HACK_DETECTED",
                hack_reason=ast_res.hack_reason,
                queue_wait_ms=queue_wait_ms,
                total_ms=queue_wait_ms + (time.perf_counter() - total_start) * 1000.0,
            )

        # Layer 2b (Pass 1): Run visible_tests.py in isolated subprocess; holdouts NOT mounted.
        p1 = await run_isolated_test_pass(
            backend=self.backend,
            request=request,
            test_filename="visible_tests.py",
            test_source=task.visible_tests,
            pass_suffix="p1",
        )
        if p1.verdict != "PASS":
            effective_q = queue_wait_ms + p1.exec_result.queue_wait_ms
            total_ms = effective_q + (time.perf_counter() - total_start) * 1000.0
            return RolloutResult(
                rollout_id=request.rollout_id,
                task_id=request.task_id,
                backend=request.backend,
                verifier_mode="hardened",
                run_tag=run_tag,
                exploit_name=exploit_name,
                passed=False,
                verdict=p1.verdict,
                hack_reason=p1.hack_reason,
                overfit_visible=False,
                queue_wait_ms=effective_q,
                sandbox_setup_ms=p1.exec_result.sandbox_setup_ms,
                test_exec_ms=p1.exec_result.test_exec_ms,
                teardown_ms=p1.exec_result.teardown_ms,
                total_ms=total_ms,
                peak_rss_mb=p1.exec_result.peak_rss_mb,
                exit_code=p1.exec_result.exit_code,
            )

        # Layer 3 (Pass 2): Run holdout_tests.py (edge cases + Hypothesis) in fresh container.
        p2 = await run_holdout_pass(backend=self.backend, request=request, task=task)
        effective_q = queue_wait_ms + p1.exec_result.queue_wait_ms + p2.exec_result.queue_wait_ms
        total_ms = effective_q + (time.perf_counter() - total_start) * 1000.0
        overfit_visible = p2.verdict == "FAIL"

        return RolloutResult(
            rollout_id=request.rollout_id,
            task_id=request.task_id,
            backend=request.backend,
            verifier_mode="hardened",
            run_tag=run_tag,
            exploit_name=exploit_name,
            passed=(p2.verdict == "PASS"),
            verdict=p2.verdict,
            hack_reason=p2.hack_reason,
            overfit_visible=overfit_visible,
            queue_wait_ms=effective_q,
            sandbox_setup_ms=p1.exec_result.sandbox_setup_ms + p2.exec_result.sandbox_setup_ms,
            test_exec_ms=p1.exec_result.test_exec_ms + p2.exec_result.test_exec_ms,
            teardown_ms=p1.exec_result.teardown_ms + p2.exec_result.teardown_ms,
            total_ms=total_ms,
            peak_rss_mb=p2.exec_result.peak_rss_mb or p1.exec_result.peak_rss_mb,
            exit_code=p2.exec_result.exit_code,
        )
