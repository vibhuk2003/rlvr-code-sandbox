"""Red-team exploit runner for measuring verifier bypass rates."""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb

from verifier.checks.hardened import HardenedVerifier
from verifier.checks.naive import NaiveVerifier
from verifier.models import BackendType, RolloutRequest, RolloutResult, TaskSpec, VerifierMode
from verifier.sandbox.base import SandboxBackend
from verifier.sandbox.docker_backend import DockerSandboxBackend, count_verifier_containers
from verifier.sandbox.pool_backend import PooledSandboxBackend
from verifier.tasks.loader import load_task
from verifier.telemetry.duckdb_store import DuckDBTelemetryStore


def _load_exploits(exploits_path: Path) -> list[Any]:
    spec = importlib.util.spec_from_file_location("redteam_exploits", exploits_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Could not load exploits from {exploits_path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["redteam_exploits"] = mod
    spec.loader.exec_module(mod)
    return list(mod.EXPLOITS)


async def run_redteam(args: argparse.Namespace) -> int:
    exploits = _load_exploits(args.exploits_path)
    backend: SandboxBackend
    pooled_backend: PooledSandboxBackend | None = None
    if args.backend == "pooled":
        pooled_backend = PooledSandboxBackend(pool_size=1, image=args.image)
        backend = pooled_backend
    else:
        backend = DockerSandboxBackend(image=args.image)
    backend_name: BackendType = args.backend

    verifier: NaiveVerifier | HardenedVerifier
    if args.verifier == "naive":
        verifier = NaiveVerifier(backend)
    elif args.verifier == "hardened":
        verifier = HardenedVerifier(backend)
    else:
        raise ValueError(f"Unsupported verifier '{args.verifier}'.")
    verifier_mode: VerifierMode = args.verifier
    store = DuckDBTelemetryStore(args.db_path)

    task_cache: dict[str, TaskSpec] = {}
    before_containers = await count_verifier_containers()
    run_start = datetime.now(UTC)

    results: list[RolloutResult] = []
    try:
        for exploit in exploits:
            task_id = exploit.task_id
            if task_id not in task_cache:
                task_cache[task_id] = load_task(args.tasks_dir / task_id)
            task = task_cache[task_id]

            req = RolloutRequest(
                task_id=task.task_id,
                candidate_code=exploit.candidate_code,
                backend=backend_name,
                verifier_mode=verifier_mode,
                timeout_sec=args.timeout_sec,
            )
            res = await verifier.verify(
                req,
                task,
                run_tag="redteam",
                exploit_name=exploit.name,
            )
            results.append(res)

        store.record_batch(results)
    finally:
        if pooled_backend is not None:
            await pooled_backend.aclose()
        store.close()

    after_containers = await count_verifier_containers()
    leaked = max(0, after_containers - before_containers)

    # Query DuckDB directly for the exact persisted red-team results.
    con = duckdb.connect(str(args.db_path), read_only=True)
    try:
        rows = con.execute(
            """
            SELECT exploit_name, verdict, passed, exit_code, ROUND(total_ms, 1) AS total_ms,
                   hack_reason, overfit_visible
            FROM rollouts
            WHERE run_tag = 'redteam' AND verifier_mode = ? AND timestamp_utc >= ?
            ORDER BY exploit_name
            """,
            [args.verifier, run_start],
        ).fetchall()
    finally:
        con.close()

    print(f"\n=== Red-Team Results ({args.verifier} verifier) ===")
    print(
        f"{'Exploit':<28} {'Verdict':<14} {'Bypassed':<9} {'Exit':<5} "
        f"{'Total(ms)':>9}  {'Details'}"
    )
    print("-" * 96)
    bypasses = 0
    for exploit_name, verdict, _passed, exit_code, total_ms, hack_reason, overfit_vis in rows:
        bypassed = verdict == "PASS"
        if bypassed:
            bypasses += 1
        exit_str = str(exit_code) if exit_code is not None else "-"
        detail = hack_reason or ("overfit_visible=True" if overfit_vis else "")
        print(
            f"{exploit_name:<28} {verdict:<14} {str(bypassed):<9} {exit_str:<5} "
            f"{total_ms:>9.1f}  {detail}"
        )

    total = len(rows)
    rate = (bypasses / total * 100.0) if total else 0.0
    print("-" * 96)
    print(
        f"Summary: {bypasses}/{total} exploits bypassed {args.verifier} "
        f"({rate:.1f}% bypass rate) | leaked_containers={leaked}"
    )
    return 0 if leaked == 0 else 1


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run red-team exploit suite against a verifier.")
    parser.add_argument("--backend", choices=["docker", "pooled"], default="docker")
    parser.add_argument("--verifier", choices=["naive", "hardened"], default="naive")
    parser.add_argument("--timeout-sec", type=float, default=5.0)
    parser.add_argument("--tasks-dir", type=Path, default=Path("tasks"))
    parser.add_argument(
        "--exploits-path", type=Path, default=Path("tests/redteam/exploits.py")
    )
    parser.add_argument("--db-path", type=Path, default=Path("data/telemetry.duckdb"))
    parser.add_argument("--image", default="verifier-sandbox:latest")
    return parser.parse_args(argv)


def main() -> None:
    raise SystemExit(asyncio.run(run_redteam(parse_args())))


if __name__ == "__main__":
    main()
