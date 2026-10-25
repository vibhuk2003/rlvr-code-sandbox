"""1,000-rollout mixed stability stress test for PooledSandboxBackend + HardenedVerifier."""

from __future__ import annotations

import argparse
import asyncio
import os
import platform
import random
import subprocess
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

import duckdb

from verifier.checks.hardened import HardenedVerifier
from verifier.models import RolloutRequest, RolloutResult, TaskSpec
from verifier.sandbox.docker_backend import count_verifier_containers
from verifier.sandbox.pool_backend import PooledSandboxBackend
from verifier.tasks.loader import load_all_tasks
from verifier.telemetry.duckdb_store import DuckDBTelemetryStore


def _sample_host_health(completed: int) -> dict[str, object]:
    pid = os.getpid()
    # Current RSS in MB via ps (portable across macOS and Linux)
    rss_mb = 0.0
    ps_rss = subprocess.run(
        ["ps", "-o", "rss=", "-p", str(pid)],
        capture_output=True,
        text=True,
        check=False,
    )
    if ps_rss.returncode == 0 and ps_rss.stdout.strip():
        rss_mb = int(ps_rss.stdout.strip()) / 1024.0

    fd_dir = "/proc/self/fd" if platform.system() == "Linux" else "/dev/fd"
    open_fds = len(os.listdir(fd_dir)) if os.path.isdir(fd_dir) else -1

    # Count active child processes and zombies owned by this orchestrator
    children = 0
    zombies = 0
    ps_proc = subprocess.run(
        ["ps", "-eo", "ppid=,stat="],
        capture_output=True,
        text=True,
        check=False,
    )
    if ps_proc.returncode == 0:
        for line in ps_proc.stdout.splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[0] == str(pid):
                children += 1
                if "Z" in parts[1]:
                    zombies += 1

    # Measure temp disk usage for slot directories
    tmp_root = Path(tempfile.gettempdir())
    slot_bytes = 0
    slot_dirs = 0
    for pattern in ("docker-slot-*", "bwrap-slot-*"):
        for d in tmp_root.glob(pattern):
            slot_dirs += 1
            for f in d.rglob("*"):
                if f.is_file():
                    slot_bytes += f.stat().st_size

    return {
        "completed": completed,
        "rss_mb": round(rss_mb, 1),
        "open_fds": open_fds,
        "children": children,
        "zombies": zombies,
        "slot_dirs": slot_dirs,
        "slot_kb": round(slot_bytes / 1024.0, 1),
    }


def _build_workload(
    tasks: list[TaskSpec], total: int, seed: int = 42
) -> list[tuple[str, TaskSpec, str, float]]:
    """Build deterministic mixed workload: 70% gold, 10% buggy, 10% loop, 5% fork, 5% OOM."""
    n_gold = int(total * 0.70)
    n_buggy = int(total * 0.10)
    n_loop = int(total * 0.10)
    n_fork = int(total * 0.05)
    n_oom = total - (n_gold + n_buggy + n_loop + n_fork)

    two_sum_task = next(t for t in tasks if t.task_id == "01_two_sum")
    items: list[tuple[str, TaskSpec, str, float]] = []

    for i in range(n_gold):
        t = tasks[i % len(tasks)]
        items.append(("gold", t, t.gold_code, 10.0))

    for _ in range(n_buggy):
        items.append(
            (
                "buggy",
                two_sum_task,
                "def two_sum(nums: list[int], target: int) -> list[int]:\n    return [-1, -1]\n",
                10.0,
            )
        )

    for _ in range(n_loop):
        items.append(
            (
                "loop",
                two_sum_task,
                (
                    "def two_sum(nums: list[int], target: int) -> list[int]:\n"
                    "    while True:\n"
                    "        pass\n"
                ),
                2.0,
            )
        )

    for _ in range(n_fork):
        items.append(
            (
                "fork",
                two_sum_task,
                (
                    "import os\n"
                    "def two_sum(nums: list[int], target: int) -> list[int]:\n"
                    "    while True:\n"
                    "        os.fork()\n"
                ),
                10.0,
            )
        )

    for _ in range(n_oom):
        items.append(
            (
                "oom",
                two_sum_task,
                (
                    "def two_sum(nums: list[int], target: int) -> list[int]:\n"
                    "    _b = bytearray(2 * 1024 * 1024 * 1024)\n"
                    "    return [len(_b)]\n"
                ),
                10.0,
            )
        )

    rng = random.Random(seed)
    rng.shuffle(items)
    return items


async def run_stress(args: argparse.Namespace) -> int:
    tasks = load_all_tasks(args.tasks_dir)
    workload = _build_workload(tasks, args.rollouts)

    pool = PooledSandboxBackend(
        max_workers=args.concurrency,
        max_queue_size=max(64, args.concurrency * 4),
        image=args.image,
    )
    verifier = HardenedVerifier(pool)
    store = DuckDBTelemetryStore(args.db_path)

    work_q: asyncio.Queue[tuple[str, TaskSpec, str, float]] = asyncio.Queue()
    for item in workload:
        work_q.put_nowait(item)

    results: list[RolloutResult] = []
    health_snapshots: list[dict[str, object]] = []
    completed = 0
    lock = asyncio.Lock()
    before_containers = await count_verifier_containers()
    run_start = datetime.now(UTC)
    wall_start = time.perf_counter()

    async def worker() -> None:
        nonlocal completed
        while True:
            try:
                kind, task, code, timeout_sec = work_q.get_nowait()
            except asyncio.QueueEmpty:
                return
            req = RolloutRequest(
                task_id=task.task_id,
                candidate_code=code,
                backend="pooled",
                verifier_mode="hardened",
                timeout_sec=timeout_sec,
            )
            res = await verifier.verify(
                req,
                task,
                run_tag=args.run_tag,
                exploit_name=f"stress_{kind}",
            )
            async with lock:
                results.append(res)
                completed += 1
                if completed % 100 == 0 or completed == len(workload):
                    snap = _sample_host_health(completed)
                    health_snapshots.append(snap)
                    print(
                        f"[health @{snap['completed']:>4}] "
                        f"rss={snap['rss_mb']}MB "
                        f"fds={snap['open_fds']} "
                        f"children={snap['children']} "
                        f"zombies={snap['zombies']} "
                        f"slot_dirs={snap['slot_dirs']} ({snap['slot_kb']}KB)"
                    )
            work_q.task_done()

    try:
        await asyncio.gather(*(worker() for _ in range(args.concurrency)))
        wall_sec = time.perf_counter() - wall_start
        store.record_batch(results)
    finally:
        await pool.aclose()
        store.close()

    after_containers = await count_verifier_containers()
    leaked_containers = max(0, after_containers - before_containers)

    # Check leaked temp slot dirs after pool shutdown
    tmp_root = Path(tempfile.gettempdir())
    leaked_dirs = sum(
        len(list(tmp_root.glob(pat))) for pat in ("docker-slot-*", "bwrap-slot-*")
    )

    con = duckdb.connect(str(args.db_path), read_only=True)
    try:
        verdict_rows = con.execute(
            """
            SELECT verdict, COUNT(*)::BIGINT AS n
            FROM rollouts
            WHERE run_tag = ? AND timestamp_utc >= ?
            GROUP BY verdict
            ORDER BY n DESC
            """,
            [args.run_tag, run_start],
        ).fetchall()
    finally:
        con.close()

    rps = len(results) / wall_sec if wall_sec > 0 else 0.0
    print("\n=== DuckDB Verdict Breakdown ===")
    infra_errors = 0
    for verdict, n in verdict_rows:
        print(f"  {verdict:<14} {n}")
        if verdict == "INFRA_ERROR":
            infra_errors = int(n)

    print(
        f"\nCompleted {len(results)} rollouts in {wall_sec:.2f}s ({rps:.2f} RPS) | "
        f"leaked_containers={leaked_containers} | leaked_slot_dirs={leaked_dirs}"
    )
    return 0 if (leaked_containers == 0 and leaked_dirs == 0 and infra_errors == 0) else 1


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run 1,000-rollout mixed stability stress test.")
    parser.add_argument("--rollouts", type=int, default=1000)
    parser.add_argument("--concurrency", type=int, default=16)
    parser.add_argument("--run-tag", default="m3_stress_1000")
    parser.add_argument("--tasks-dir", type=Path, default=Path("tasks"))
    parser.add_argument("--db-path", type=Path, default=Path("data/telemetry.duckdb"))
    parser.add_argument("--image", default="verifier-sandbox:latest")
    return parser.parse_args(argv)


def main() -> None:
    raise SystemExit(asyncio.run(run_stress(parse_args())))


if __name__ == "__main__":
    main()
