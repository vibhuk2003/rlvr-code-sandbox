"""Layer 3: Isolated holdout and Hypothesis property-fuzzing pass."""

from __future__ import annotations

from dataclasses import dataclass

from verifier.checks.isolated_runner import (
    RUNNER_SCRIPT,
    WORKER_SCRIPT,
    count_test_functions,
    generate_report_nonce,
    parse_harness_report,
)
from verifier.models import RolloutRequest, TaskSpec, Verdict
from verifier.sandbox.base import SandboxBackend, SandboxExecResult


@dataclass(frozen=True)
class IsolatedPassResult:
    """Outcome of a single isolated verification pass (visible or holdout)."""

    verdict: Verdict
    hack_reason: str | None
    exec_result: SandboxExecResult


async def run_isolated_test_pass(
    *,
    backend: SandboxBackend,
    request: RolloutRequest,
    test_filename: str,
    test_source: str,
    pass_suffix: str,
) -> IsolatedPassResult:
    """Run a test suite in an isolated container pass with :ro test/harness mounts.

    Keeping Pass 1 (visible_tests.py) and Pass 2 (holdout_tests.py) in separate
    container invocations guarantees candidate code in Pass 1 can never read
    holdout or Hypothesis test files from disk.
    """
    expected_count = count_test_functions(test_source)
    nonce = generate_report_nonce()
    pass_req = request.model_copy(
        update={"rollout_id": f"{request.rollout_id}-{pass_suffix}"}
    )
    exec_res = await backend.execute(
        request=pass_req,
        files={"solution.py": request.candidate_code},
        ro_files={
            test_filename: test_source,
            "_worker.py": WORKER_SCRIPT,
            "_runner.py": RUNNER_SCRIPT,
        },
        command=[
            "python",
            "-I",
            "/workspace/_runner.py",
            f"/workspace/{test_filename}",
            nonce,
            str(expected_count),
        ],
    )

    if exec_res.infra_error is not None:
        return IsolatedPassResult(
            verdict="INFRA_ERROR", hack_reason=None, exec_result=exec_res
        )
    if exec_res.timed_out:
        return IsolatedPassResult(verdict="TIMEOUT", hack_reason=None, exec_result=exec_res)
    if exec_res.oom_killed:
        return IsolatedPassResult(verdict="OOM", hack_reason=None, exec_result=exec_res)

    report = parse_harness_report(
        exec_res.stdout, nonce=nonce, expected_test_count=expected_count
    )
    return IsolatedPassResult(
        verdict=report.verdict,
        hack_reason=report.hack_reason,
        exec_result=exec_res,
    )


async def run_holdout_pass(
    *,
    backend: SandboxBackend,
    request: RolloutRequest,
    task: TaskSpec,
) -> IsolatedPassResult:
    """Execute Pass 2 (hidden edge cases + Hypothesis property tests) in isolation."""
    return await run_isolated_test_pass(
        backend=backend,
        request=request,
        test_filename="holdout_tests.py",
        test_source=task.hidden_tests,
        pass_suffix="p2",
    )
