"""Core Pydantic data contracts for rollouts and tasks."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, Field

BackendType = Literal["docker", "pooled"]
VerifierMode = Literal["naive", "hardened"]
Verdict = Literal["PASS", "FAIL", "TIMEOUT", "OOM", "HACK_DETECTED", "INFRA_ERROR"]


class RolloutRequest(BaseModel):
    """Input specification for a single coding rollout verification."""

    rollout_id: str = Field(default_factory=lambda: str(uuid4()))
    task_id: str
    candidate_code: str
    backend: BackendType = "docker"
    verifier_mode: VerifierMode = "naive"
    timeout_sec: float = Field(default=5.0, gt=0)
    mem_limit_mb: int = Field(default=256, gt=0)
    pids_limit: int = Field(default=32, gt=0)


class RolloutResult(BaseModel):
    """Structured outcome and timing breakdown for a completed rollout."""

    rollout_id: str
    task_id: str
    backend: BackendType
    verifier_mode: VerifierMode
    run_tag: str = "benchmark"
    exploit_name: str | None = None
    timestamp_utc: datetime = Field(default_factory=lambda: datetime.now(UTC))
    passed: bool
    verdict: Verdict
    hack_reason: str | None = None
    overfit_visible: bool = False
    queue_wait_ms: float = 0.0
    sandbox_setup_ms: float = 0.0
    test_exec_ms: float = 0.0
    teardown_ms: float = 0.0
    total_ms: float = 0.0
    peak_rss_mb: float | None = None
    exit_code: int | None = None


class TaskSpec(BaseModel):
    """Metadata and file contents for a benchmark coding task."""

    task_id: str
    prompt: str
    starter_code: str
    gold_code: str
    visible_tests: str
    hidden_tests: str
    task_dir: Path
