"""Benchmark CLI for running concurrent rollouts and recording DuckDB telemetry."""

from __future__ import annotations

import argparse
import asyncio
import time
from datetime import UTC, datetime
from pathlib import Path

from verifier.checks.hardened import HardenedVerifier
from verifier.checks.naive import NaiveVerifier
from verifier.models import BackendType, RolloutRequest, RolloutResult, TaskSpec, VerifierMode
from verifier.sandbox.base import SandboxBackend
from verifier.sandbox.docker_backend import DockerSandboxBackend, count_verifier_containers
from verifier.sandbox.pool_backend import PooledSandboxBackend
from verifier.tasks.loader import load_all_tasks
from verifier.telemetry.duckdb_store import DuckDBTelemetryStore


async def run_benchmark_slice(
    *,
    tasks: list[TaskSpec],
    verifier: NaiveVerifier | HardenedVerifier,
    backend: BackendType,
    verifier_mode: VerifierMode,
    concurrency: int,
    rollouts: int,
    timeout_sec: float,
    run_tag: str = "benchmark",
) -> tuple[list[RolloutResult], float]:
    """Execute `rollouts` across `tasks` using `concurrency` bounded worker coroutines."""
    work_queue: asyncio.Queue[int] = asyncio.Queue()
    for idx in range(rollouts):
        work_queue.put_nowait(idx)

    results: list[RolloutResult] = []

    async def worker() -> None:
        while True:
            try:
                idx = work_queue.get_nowait()
            except asyncio.QueueEmpty:
                return
            task = tasks[idx % len(tasks)]
            req = RolloutRequest(
                task_id=task.task_id,
                candidate_code=task.gold_code,
                backend=backend,
                verifier_mode=verifier_mode,
                timeout_sec=timeout_sec,
            )
            res = await verifier.verify(
                req, task, queue_wait_ms=0.0, run_tag=run_tag
            )
            results.append(res)
            work_queue.task_done()

    wall_start = time.perf_counter()
    await asyncio.gather(*(worker() for _ in range(min(concurrency, rollouts))))
    wall_sec = time.perf_counter() - wall_start
    return results, wall_sec


async def async_main(args: argparse.Namespace) -> int:
    tasks = load_all_tasks(args.tasks_dir)
    if not tasks:
        raise RuntimeError(f"No tasks found in {args.tasks_dir}")

    backend_impl: SandboxBackend
    if args.backend == "docker":
        backend_impl = DockerSandboxBackend(image=args.image)
    elif args.backend == "pooled":
        pool_sz = args.pool_size or max(
            int(c.strip()) for c in args.concurrency.split(",") if c.strip()
        )
        backend_impl = PooledSandboxBackend(
            pool_size=pool_sz, max_queue_size=max(64, pool_sz * 2), image=args.image
        )
    else:
        raise ValueError(f"Unsupported backend: {args.backend}")
    verifier: NaiveVerifier | HardenedVerifier
    if args.verifier == "naive":
        verifier = NaiveVerifier(backend_impl)
    else:
        verifier = HardenedVerifier(backend_impl)
    verifier_mode: VerifierMode = args.verifier
    store = DuckDBTelemetryStore(args.db_path)

    concurrencies = [int(c.strip()) for c in args.concurrency.split(",") if c.strip()]
    exit_status = 0

    try:
        before_containers = await count_verifier_containers()
        for conc in concurrencies:
            slice_start = datetime.now(UTC)
            slice_tag = f"{args.run_tag}_c{conc}" if args.run_tag != "benchmark" else "benchmark"
            results, wall_sec = await run_benchmark_slice(
                tasks=tasks,
                verifier=verifier,
                backend=args.backend,
                verifier_mode=verifier_mode,
                concurrency=conc,
                rollouts=args.rollouts,
                timeout_sec=args.timeout_sec,
                run_tag=slice_tag,
            )
            store.record_batch(results)
            if isinstance(backend_impl, DockerSandboxBackend):
                after_containers = await count_verifier_containers()
                leaked = max(0, after_containers - before_containers)
            else:
                leaked = 0

            summary = store.summarize(
                backend=args.backend,
                verifier_mode=verifier_mode,
                since_utc=slice_start,
                wall_clock_sec=wall_sec,
            )
            print(
                f"[{verifier_mode} c={conc:>2}] "
                f"rollouts={summary.total_rollouts} "
                f"pass={summary.passed_count}/{summary.total_rollouts} "
                f"({summary.pass_rate * 100:.1f}%) "
                f"p50={summary.p50_ms:.1f}ms "
                f"p95={summary.p95_ms:.1f}ms "
                f"p99={summary.p99_ms:.1f}ms "
                f"rps={summary.rps:.2f} "
                f"leaked_containers={leaked}"
            )
            if summary.passed_count != summary.total_rollouts or leaked > 0:
                exit_status = 1

        if args.parquet_out:
            out_path = store.export_parquet(args.parquet_out)
            print(f"Exported Parquet telemetry to {out_path}")
    finally:
        if isinstance(backend_impl, PooledSandboxBackend):
            await backend_impl.aclose()
            after_containers = await count_verifier_containers()
            if after_containers > before_containers:
                print(f"ERROR: leaked {after_containers - before_containers} pool containers")
                exit_status = 1
        store.close()

    return exit_status


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run coding RL sandbox benchmark.")
    parser.add_argument("--backend", choices=["docker", "pooled"], default="docker")
    parser.add_argument("--pool-size", type=int, default=None)
    parser.add_argument("--verifier", choices=["naive", "hardened"], default="naive")
    parser.add_argument("--run-tag", default="benchmark")
    parser.add_argument(
        "--concurrency", default="1,8,16", help="Comma-separated concurrency levels"
    )
    parser.add_argument("--rollouts", type=int, default=100, help="Rollouts per concurrency level")
    parser.add_argument("--timeout-sec", type=float, default=5.0)
    parser.add_argument("--tasks-dir", type=Path, default=Path("tasks"))
    parser.add_argument("--db-path", type=Path, default=Path("data/telemetry.duckdb"))
    parser.add_argument("--parquet-out", type=Path, default=None)
    parser.add_argument("--image", default="verifier-sandbox:latest")
    return parser.parse_args(argv)


def main() -> None:
    raise SystemExit(asyncio.run(async_main(parse_args())))


if __name__ == "__main__":
    main()
