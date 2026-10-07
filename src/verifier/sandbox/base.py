"""Abstract sandbox execution interface and raw execution output."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from verifier.models import RolloutRequest


@dataclass(frozen=True)
class SandboxExecResult:
    """Raw outcome from executing a command inside an isolated sandbox."""

    exit_code: int | None
    stdout: str
    stderr: str
    timed_out: bool
    oom_killed: bool
    infra_error: str | None
    sandbox_setup_ms: float
    test_exec_ms: float
    teardown_ms: float
    queue_wait_ms: float = 0.0
    peak_rss_mb: float | None = None


class SandboxBackend(Protocol):
    """Protocol implemented by all sandbox backends (Docker, Pooled)."""

    async def execute(
        self,
        request: RolloutRequest,
        files: dict[str, str],
        command: list[str],
        *,
        ro_files: dict[str, str] | None = None,
    ) -> SandboxExecResult:
        """Stage files, mount ro_files read-only, run command, and return raw stats."""
        ...
