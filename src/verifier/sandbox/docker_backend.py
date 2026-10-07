"""Docker-based sandbox backend with strict resource limits and zero container leaks."""

from __future__ import annotations

import asyncio
import contextlib
import shutil
import tempfile
import time
from pathlib import Path

from verifier.models import RolloutRequest
from verifier.sandbox.base import SandboxExecResult

DEFAULT_SANDBOX_IMAGE = "verifier-sandbox:latest"


class DockerSandboxBackend:
    """Runs untrusted candidate code in an ephemeral, locked-down Docker container."""

    def __init__(self, image: str = DEFAULT_SANDBOX_IMAGE) -> None:
        self.image = image

    async def execute(
        self,
        request: RolloutRequest,
        files: dict[str, str],
        command: list[str],
        *,
        ro_files: dict[str, str] | None = None,
    ) -> SandboxExecResult:
        """Stage candidate files, mount ro_files :ro after staging, and reap container."""
        container_name = f"verifier-{request.rollout_id}"
        setup_start = time.perf_counter()
        tmp_dir = Path(tempfile.mkdtemp(prefix=f"sb-{request.rollout_id[:8]}-"))
        ro_dir = Path(tempfile.mkdtemp(prefix=f"sbro-{request.rollout_id[:8]}-"))

        try:
            self._stage_files(tmp_dir, files)
            ro_mounts: list[tuple[Path, str]] = []
            if ro_files:
                self._stage_files(ro_dir, ro_files)
                for rel_path in ro_files:
                    ro_mounts.append((ro_dir / rel_path, f"/workspace/{rel_path}"))

            docker_cmd = self._build_docker_cmd(
                container_name, tmp_dir, request, command, ro_mounts=ro_mounts
            )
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
                    *docker_cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
            except FileNotFoundError as exc:
                exec_ms = (time.perf_counter() - exec_start) * 1000.0
                return SandboxExecResult(
                    exit_code=None,
                    stdout="",
                    stderr="",
                    timed_out=False,
                    oom_killed=False,
                    infra_error=f"Docker CLI not found: {exc}",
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
                if exit_code == 137:
                    oom_killed = await self._check_oom_killed(container_name)
                if exit_code == 125:
                    infra_error = stderr_str.strip() or "Docker daemon/run error (exit 125)"
            except TimeoutError:
                timed_out = True
                await self._kill_process(proc)

            exec_ms = (time.perf_counter() - exec_start) * 1000.0
        finally:
            teardown_start = time.perf_counter()
            await self._force_remove_container(container_name)
            shutil.rmtree(tmp_dir, ignore_errors=True)
            shutil.rmtree(ro_dir, ignore_errors=True)
            teardown_ms = (time.perf_counter() - teardown_start) * 1000.0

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

    def _stage_files(self, root_dir: Path, files: dict[str, str]) -> None:
        root_resolved = root_dir.resolve()
        for rel_path, content in files.items():
            dest = (root_dir / rel_path).resolve()
            # Block path traversal outside the ephemeral staging directory.
            if not dest.is_relative_to(root_resolved):
                raise ValueError(f"Refusing path outside workspace: {rel_path}")
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(content, encoding="utf-8")

    def _build_docker_cmd(
        self,
        container_name: str,
        tmp_dir: Path,
        request: RolloutRequest,
        command: list[str],
        *,
        ro_mounts: list[tuple[Path, str]] | None = None,
    ) -> list[str]:
        mem_arg = f"{request.mem_limit_mb}m"
        cmd = [
            "docker",
            "run",
            "--name",
            container_name,
            # Disable all networking to prevent data exfiltration or external test-oracle fetches.
            "--network=none",
            # Cap memory and disable swap so memory bombs OOM cleanly instead of thrashing host.
            f"--memory={mem_arg}",
            f"--memory-swap={mem_arg}",
            # Cap CPU and PIDs to neutralize fork bombs and CPU starvation against sibling workers.
            "--cpus=1",
            f"--pids-limit={request.pids_limit}",
            # Mount rootfs read-only with a bounded noexec tmpfs to block persistent root tampering.
            "--read-only",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=64m",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges:true",
            "-v",
            f"{tmp_dir}:/workspace:rw",
        ]
        # Mount test/harness files :ro AFTER /workspace so candidate code cannot overwrite them.
        for host_path, container_path in ro_mounts or []:
            cmd.extend(["-v", f"{host_path}:{container_path}:ro"])
        cmd.extend([self.image, *command])
        return cmd

    async def _kill_process(self, proc: asyncio.subprocess.Process) -> None:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(proc.wait(), timeout=2.0)

    async def _check_oom_killed(self, container_name: str) -> bool:
        try:
            proc = await asyncio.create_subprocess_exec(
                "docker",
                "inspect",
                "-f",
                "{{.State.OOMKilled}}",
                container_name,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            stdout_b, _ = await asyncio.wait_for(proc.communicate(), timeout=2.0)
            return stdout_b.decode("utf-8", errors="replace").strip().lower() == "true"
        except (TimeoutError, FileNotFoundError):
            return False

    async def _force_remove_container(self, container_name: str) -> None:
        try:
            proc = await asyncio.create_subprocess_exec(
                "docker",
                "rm",
                "-f",
                container_name,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await asyncio.wait_for(proc.wait(), timeout=5.0)
        except (TimeoutError, FileNotFoundError):
            pass


async def count_verifier_containers() -> int:
    """Return the number of existing Docker containers whose names start with 'verifier-'."""
    proc = await asyncio.create_subprocess_exec(
        "docker",
        "ps",
        "-a",
        "--filter",
        "name=^verifier-",
        "--format",
        "{{.Names}}",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout_b, stderr_b = await proc.communicate()
    if proc.returncode != 0:
        err = stderr_b.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"Failed to list Docker containers: {err}")
    raw = stdout_b.decode("utf-8", errors="replace").splitlines()
    lines = [line for line in raw if line.strip()]
    return len(lines)
