"""High-throughput pooled sandbox backend with bounded slot queue and atomic recycling."""

from __future__ import annotations

import asyncio
import contextlib
import platform
import shutil
import tempfile
import time
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from verifier.models import RolloutRequest
from verifier.sandbox.base import SandboxExecResult
from verifier.sandbox.bwrap_slot import BwrapSandboxSlot
from verifier.sandbox.docker_backend import DEFAULT_SANDBOX_IMAGE


class DockerSandboxSlot:
    """Pre-warmed, locked-down Docker container slot reused across rollouts via docker exec."""

    def __init__(self, slot_id: int, image: str = DEFAULT_SANDBOX_IMAGE) -> None:
        self.slot_id = slot_id
        self.image = image
        self.container_name = f"verifier-slot-{slot_id}-{uuid4().hex[:8]}"
        self._slot_root = Path(tempfile.mkdtemp(prefix=f"docker-slot-{slot_id}-"))
        self._work_dir = self._slot_root / "work"
        self._ro_dir = self._slot_root / "ro"
        self._work_dir.mkdir(parents=True, exist_ok=True)
        self._ro_dir.mkdir(parents=True, exist_ok=True)
        self._started = False

    async def ensure_started(self, request: RolloutRequest) -> None:
        """Start the persistent locked-down container once per slot lifecycle."""
        if self._started:
            return
        mem_arg = f"{request.mem_limit_mb}m"
        cmd = [
            "docker",
            "run",
            "-d",
            "--name",
            self.container_name,
            # Disable all networking to prevent data exfiltration or external test-oracle fetches.
            "--network=none",
            # Cap memory and disable swap so memory bombs OOM cleanly instead of thrashing host.
            f"--memory={mem_arg}",
            f"--memory-swap={mem_arg}",
            # Cap CPU and PIDs to neutralize fork bombs and CPU starvation against sibling slots.
            "--cpus=1",
            f"--pids-limit={request.pids_limit}",
            # Mount rootfs read-only with bounded noexec tmpfs to block persistent root tampering.
            "--read-only",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=64m",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges:true",
            "-v",
            f"{self._work_dir}:/workspace:rw",
            # Mount test/harness files :ro at /harness so candidate code cannot overwrite them.
            "-v",
            f"{self._ro_dir}:/harness:ro",
            self.image,
            "sleep",
            "infinity",
        ]
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr_b = await proc.communicate()
        if proc.returncode != 0:
            err = stderr_b.decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"Failed to start slot container {self.container_name}: {err}")
        self._started = True

    async def execute(
        self,
        request: RolloutRequest,
        files: dict[str, str],
        command: list[str],
        *,
        ro_files: dict[str, str] | None = None,
    ) -> SandboxExecResult:
        """Stage files into slot dirs, run command via docker exec, and recycle on timeout/OOM."""
        setup_start = time.perf_counter()
        self._clear_dir(self._work_dir)
        self._clear_dir(self._ro_dir)
        self._stage_files(self._work_dir, files)
        if ro_files:
            self._stage_files(self._ro_dir, ro_files)

        await self.ensure_started(request)
        remapped_cmd = self._remap_ro_paths(command, ro_files)
        setup_ms = (time.perf_counter() - setup_start) * 1000.0

        exec_start = time.perf_counter()
        timed_out = False
        oom_killed = False
        infra_error: str | None = None
        exit_code: int | None = None
        stdout_str = ""
        stderr_str = ""
        needs_recycle = False

        proc = await asyncio.create_subprocess_exec(
            "docker",
            "exec",
            self.container_name,
            *remapped_cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout_b, stderr_b = await asyncio.wait_for(
                proc.communicate(),
                timeout=request.timeout_sec,
            )
            stdout_str = stdout_b.decode("utf-8", errors="replace")
            stderr_str = stderr_b.decode("utf-8", errors="replace")
            exit_code = proc.returncode
            if exit_code != 0:
                needs_recycle = True
                if exit_code == 137 or await self._check_container_oom():
                    oom_killed = True
                elif exit_code == 125:
                    infra_error = stderr_str.strip() or "docker exec error (exit 125)"
        except TimeoutError:
            timed_out = True
            needs_recycle = True
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(proc.wait(), timeout=2.0)
        except BaseException:
            needs_recycle = True
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(proc.wait(), timeout=2.0)
            raise
        finally:
            exec_ms = (time.perf_counter() - exec_start) * 1000.0
            teardown_start = time.perf_counter()
            self._clear_dir(self._work_dir)
            self._clear_dir(self._ro_dir)
            if needs_recycle:
                # Atomically destroy the container PID/cgroup tree on timeout/OOM/cancel.
                await self._destroy_container()
            else:
                await self._clean_container_tmp()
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

    def _remap_ro_paths(
        self, command: list[str], ro_files: dict[str, str] | None
    ) -> list[str]:
        if not ro_files:
            return command
        ro_names = set(ro_files.keys())
        remapped: list[str] = []
        for arg in command:
            replaced = arg
            for name in ro_names:
                if arg == f"/workspace/{name}":
                    replaced = f"/harness/{name}"
                    break
            remapped.append(replaced)
        return remapped

    async def _check_container_oom(self) -> bool:
        try:
            proc = await asyncio.create_subprocess_exec(
                "docker",
                "inspect",
                "-f",
                "{{.State.OOMKilled}}",
                self.container_name,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            stdout_b, _ = await asyncio.wait_for(proc.communicate(), timeout=2.0)
            return stdout_b.decode("utf-8", errors="replace").strip().lower() == "true"
        except (TimeoutError, FileNotFoundError):
            return False

    async def _clean_container_tmp(self) -> None:
        proc = await asyncio.create_subprocess_exec(
            "docker",
            "exec",
            self.container_name,
            "sh",
            "-c",
            "rm -rf /tmp/* /tmp/.[!.]* 2>/dev/null || true",
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(proc.wait(), timeout=2.0)

    async def _destroy_container(self) -> None:
        self._started = False
        proc = await asyncio.create_subprocess_exec(
            "docker",
            "rm",
            "-f",
            self.container_name,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(proc.wait(), timeout=5.0)
        self.container_name = f"verifier-slot-{self.slot_id}-{uuid4().hex[:8]}"

    def _clear_dir(self, path: Path) -> None:
        for child in path.iterdir():
            if child.is_dir():
                shutil.rmtree(child, ignore_errors=True)
            else:
                child.unlink(missing_ok=True)

    def _stage_files(self, root_dir: Path, files: dict[str, str]) -> None:
        root_resolved = root_dir.resolve()
        for rel_path, content in files.items():
            dest = (root_dir / rel_path).resolve()
            if not dest.is_relative_to(root_resolved):
                raise ValueError(f"Refusing path outside workspace: {rel_path}")
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(content, encoding="utf-8")

    async def aclose(self) -> None:
        """Destroy container and remove host scratchpad directories."""
        await self._destroy_container()
        shutil.rmtree(self._slot_root, ignore_errors=True)


class PooledSandboxBackend:
    """Bounded pool of pre-warmed sandbox slots with backpressure."""

    def __init__(
        self,
        *,
        max_workers: int | None = None,
        pool_size: int = 1,
        max_queue_size: int = 64,
        image: str = DEFAULT_SANDBOX_IMAGE,
        driver: str = "auto",
    ) -> None:
        workers = max_workers if max_workers is not None else pool_size
        if workers <= 0:
            raise ValueError("max_workers must be >= 1")
        if max_queue_size <= 0:
            raise ValueError("max_queue_size must be >= 1")
        self.max_workers = workers
        self.pool_size = workers
        self.max_queue_size = max_queue_size
        self.image = image
        if driver == "auto":
            use_bwrap = (
                platform.system() == "Linux"
                and shutil.which("bwrap") is not None
                and shutil.which("systemd-run") is not None
            )
            self.driver = "bwrap" if use_bwrap else "docker_slot"
        else:
            self.driver = driver

        self._slots: list[BwrapSandboxSlot | DockerSandboxSlot] = []
        self._queue: asyncio.Queue[BwrapSandboxSlot | DockerSandboxSlot] = asyncio.Queue()
        self._submit_sem = asyncio.Semaphore(max_queue_size)
        self._initialized = False
        self._init_lock = asyncio.Lock()

    @property
    def available_slots(self) -> int:
        """Number of idle slots currently available in the pool."""
        return self._queue.qsize()

    async def _ensure_pool(self) -> None:
        if self._initialized:
            return
        async with self._init_lock:
            if self._initialized:
                return
            for i in range(self.max_workers):
                slot: BwrapSandboxSlot | DockerSandboxSlot
                if self.driver == "bwrap":
                    slot = BwrapSandboxSlot(i)
                else:
                    slot = DockerSandboxSlot(i, image=self.image)
                self._slots.append(slot)
                self._queue.put_nowait(slot)
            self._initialized = True

    async def execute(
        self,
        request: RolloutRequest,
        files: dict[str, str],
        command: list[str],
        *,
        ro_files: dict[str, str] | None = None,
    ) -> SandboxExecResult:
        """Apply bounded backpressure, acquire a slot, execute, and always return the slot."""
        arrival = time.perf_counter()
        async with self._submit_sem:
            await self._ensure_pool()
            slot = await self._queue.get()
            queue_wait_ms = (time.perf_counter() - arrival) * 1000.0
            try:
                res = await slot.execute(request, files, command, ro_files=ro_files)
                return replace(res, queue_wait_ms=queue_wait_ms)
            finally:
                self._queue.put_nowait(slot)

    async def aclose(self) -> None:
        """Tear down all slots and scratchpad directories."""
        for slot in self._slots:
            await slot.aclose()
        self._slots.clear()
        while not self._queue.empty():
            self._queue.get_nowait()
        self._initialized = False
