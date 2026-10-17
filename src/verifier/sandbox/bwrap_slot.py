"""Linux bubblewrap + cgroups v2 single-slot sandbox primitive."""

from __future__ import annotations

import asyncio
import contextlib
import os
import shutil
import signal
import tempfile
import time
from pathlib import Path

from verifier.models import RolloutRequest
from verifier.sandbox.base import SandboxExecResult


class BwrapSandboxSlot:
    """Reusable Linux sandbox slot backed by bubblewrap namespaces and cgroups v2."""

    def __init__(self, slot_id: int) -> None:
        self.slot_id = slot_id
        self._slot_root = Path(tempfile.mkdtemp(prefix=f"bwrap-slot-{slot_id}-"))
        self._work_dir = self._slot_root / "work"
        self._ro_dir = self._slot_root / "ro"
        self._work_dir.mkdir(parents=True, exist_ok=True)
        self._ro_dir.mkdir(parents=True, exist_ok=True)

    async def execute(
        self,
        request: RolloutRequest,
        files: dict[str, str],
        command: list[str],
        *,
        ro_files: dict[str, str] | None = None,
    ) -> SandboxExecResult:
        """Reset slot scratchpad, run command inside bwrap + cgroups v2, and reap process group."""
        setup_start = time.perf_counter()
        self._reset_dir(self._work_dir)
        self._reset_dir(self._ro_dir)

        self._stage_files(self._work_dir, files)
        if ro_files:
            self._stage_files(self._ro_dir, ro_files)

        cmd = self._build_bwrap_cmd(request, command, ro_files=ro_files)
        setup_ms = (time.perf_counter() - setup_start) * 1000.0

        exec_start = time.perf_counter()
        timed_out = False
        oom_killed = False
        infra_error: str | None = None
        exit_code: int | None = None
        stdout_str = ""
        stderr_str = ""

        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                # Start a new session/process group so os.killpg reaps all fork-bomb children.
                start_new_session=True,
            )
        except FileNotFoundError as exc:
            exec_ms = (time.perf_counter() - exec_start) * 1000.0
            return SandboxExecResult(
                exit_code=None,
                stdout="",
                stderr="",
                timed_out=False,
                oom_killed=False,
                infra_error=f"bwrap/systemd-run not available: {exc}",
                sandbox_setup_ms=setup_ms,
                test_exec_ms=exec_ms,
                teardown_ms=0.0,
            )

        try:
            stdout_b, stderr_b = await asyncio.wait_for(
                proc.communicate(),
                timeout=request.timeout_sec,
            )
            stdout_str = stdout_b.decode("utf-8", errors="replace")
            stderr_str = stderr_b.decode("utf-8", errors="replace")
            exit_code = proc.returncode
            if exit_code in (137, -9):
                oom_killed = True
        except TimeoutError:
            timed_out = True
            await self._kill_process_group(proc)
        finally:
            teardown_start = time.perf_counter()
            await self._kill_process_group(proc)
            self._reset_dir(self._work_dir)
            self._reset_dir(self._ro_dir)
            teardown_ms = (time.perf_counter() - teardown_start) * 1000.0

        exec_ms = (time.perf_counter() - exec_start) * 1000.0
        return SandboxExecResult(
            exit_code=exit_code,
            stdout=stdout_str,
            stderr=stderr_str,
            timed_out=timed_out,
            oom_killed=oom_killed,
            infra_error=infra_error,
            sandbox_setup_ms=setup_ms,
            test_exec_ms=exec_ms,
            teardown_ms=teardown_ms,
        )

    def _build_bwrap_cmd(
        self,
        request: RolloutRequest,
        command: list[str],
        *,
        ro_files: dict[str, str] | None = None,
    ) -> list[str]:
        mem_arg = f"{request.mem_limit_mb}M"
        cmd = [
            # Enforce hard cgroups v2 memory, swap=0, CPU, and PID caps on the slot scope.
            "systemd-run",
            "--user",
            "--scope",
            "--quiet",
            f"-pMemoryMax={mem_arg}",
            "-pMemorySwapMax=0",
            f"-pTasksMax={request.pids_limit}",
            "-pCPUQuota=100%",
            "--",
            "bwrap",
            # Isolate PID, network, IPC, UTS, and user namespaces to block host/network access.
            "--unshare-all",
            # Ensure kernel kills the sandboxed tree if the parent verifier dies unexpectedly.
            "--die-with-parent",
            # Mount system directories read-only so candidate code cannot tamper with Python/libs.
            "--ro-bind",
            "/usr",
            "/usr",
            "--ro-bind",
            "/lib",
            "/lib",
            "--ro-bind",
            "/bin",
            "/bin",
            "--proc",
            "/proc",
            "--dev",
            "/dev",
            # Provide an ephemeral writable /tmp that is destroyed when bwrap exits.
            "--tmpfs",
            "/tmp",
            # Bind the slot's ephemeral work directory as /workspace.
            "--bind",
            str(self._work_dir),
            "/workspace",
            "--chdir",
            "/workspace",
        ]
        # Mount test/harness files :ro AFTER /workspace so candidate code cannot overwrite them.
        for rel_path in ro_files or {}:
            host_ro = self._ro_dir / rel_path
            cmd.extend(["--ro-bind", str(host_ro), f"/workspace/{rel_path}"])
        cmd.extend(["--", *command])
        return cmd

    async def _kill_process_group(self, proc: asyncio.subprocess.Process) -> None:
        if proc.returncode is not None:
            return
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(proc.wait(), timeout=2.0)

    def _reset_dir(self, path: Path) -> None:
        shutil.rmtree(path, ignore_errors=True)
        path.mkdir(parents=True, exist_ok=True)

    def _stage_files(self, root_dir: Path, files: dict[str, str]) -> None:
        root_resolved = root_dir.resolve()
        for rel_path, content in files.items():
            dest = (root_dir / rel_path).resolve()
            if not dest.is_relative_to(root_resolved):
                raise ValueError(f"Refusing path outside workspace: {rel_path}")
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(content, encoding="utf-8")

    async def aclose(self) -> None:
        """Remove slot scratchpad directories."""
        shutil.rmtree(self._slot_root, ignore_errors=True)
