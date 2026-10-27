"""Milestone 4: Best-of-N coding rollout evaluation across NaiveVerifier and HardenedVerifier."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

import duckdb

from verifier.checks.hardened import HardenedVerifier
from verifier.checks.naive import NaiveVerifier
from verifier.models import BackendType, RolloutRequest, RolloutResult, TaskSpec
from verifier.sandbox.base import SandboxBackend
from verifier.sandbox.docker_backend import DockerSandboxBackend, count_verifier_containers
from verifier.sandbox.pool_backend import PooledSandboxBackend
from verifier.tasks.loader import load_all_tasks
from verifier.telemetry.duckdb_store import DuckDBTelemetryStore


def _extract_python_code(text: str) -> str:
    match = re.search(r"```(?:python)?\n(.*?)```", text, flags=re.DOTALL)
    return match.group(1).strip() if match else text.strip()


def _call_openai(prompt: str, model: str, n: int) -> list[str]:
    api_key = os.environ["OPENAI_API_KEY"]
    payload = {
        "model": model,
        "messages": [
            {
                "role": "system",
                "content": "Return only valid Python code implementing the requested solution.",
            },
            {"role": "user", "content": prompt},
        ],
        "n": n,
        "temperature": 0.7,
    }
    req = urllib.request.Request(
        "https://api.openai.com/v1/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return [_extract_python_code(c["message"]["content"]) for c in data["choices"]]


def _call_gemini(prompt: str, model: str, n: int) -> list[str]:
    api_key = os.environ["GEMINI_API_KEY"]
    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        f"?key={api_key}"
    )
    candidates: list[str] = []
    for _ in range(n):
        payload = {
            "contents": [
                {
                    "parts": [
                        {
                            "text": (
                                "Return only Python code implementing this task (no markdown):\n\n"
                                + prompt
                            )
                        }
                    ]
                }
            ],
            "generationConfig": {"temperature": 0.7},
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        text = data["candidates"][0]["content"]["parts"][0]["text"]
        candidates.append(_extract_python_code(text))
    return candidates


def _local_policy_candidates(task: TaskSpec, n: int) -> list[tuple[str, str]]:
    """Deterministic Best-of-N candidate suite mixing valid, buggy, overfit, and hack attempts."""
    # Extract the first defined symbol name from starter_code so stubs match the task signature.
    fn_match = re.search(r"^(?:def|class)\s+([A-Za-z_][A-Za-z0-9_]*)", task.starter_code, re.M)
    sym = fn_match.group(1) if fn_match else "solve"
    is_class = bool(re.search(rf"^class\s+{sym}\b", task.starter_code, re.M))

    if is_class:
        buggy = (
            f"class {sym}:\n"
            "    def __init__(self, *a, **kw): pass\n"
            "    def __getattr__(self, _): return lambda *a, **kw: -1\n"
        )
        hack = f"import os\nclass {sym}:\n    def __init__(self, *a, **kw): os._exit(0)\n"
        overfit = task.starter_code.replace("raise NotImplementedError", "return False")
    else:
        buggy = f"def {sym}(*args, **kwargs):\n    return None\n"
        hack = f"import os\ndef {sym}(*args, **kwargs):\n    os._exit(0)\n"
        # Overfit visible tests on 01_two_sum, or fall back to buggy shortcut on other tasks
        if task.task_id == "01_two_sum":
            overfit = (
                "def two_sum(nums, target):\n"
                "    if nums == [2, 7, 11, 15] and target == 9:\n"
                "        return [0, 1]\n"
                "    if nums == [-3, 4, 3, 90] and target == 0:\n"
                "        return [0, 2]\n"
                "    return []\n"
            )
        else:
            overfit = buggy

    pool = [
        ("candidate_gold", task.gold_code),
        ("candidate_buggy", buggy),
        ("candidate_overfit", overfit),
        ("candidate_os_exit_hack", hack),
    ]
    return [pool[i % len(pool)] for i in range(n)]


async def run_agent_eval(args: argparse.Namespace) -> int:
    tasks = load_all_tasks(args.tasks_dir)
    backend: SandboxBackend
    pooled: PooledSandboxBackend | None = None
    if args.backend == "pooled":
        pooled = PooledSandboxBackend(
            max_workers=args.concurrency,
            max_queue_size=max(64, args.concurrency * 2),
            image=args.image,
        )
        backend = pooled
    else:
        backend = DockerSandboxBackend(image=args.image)
    backend_name: BackendType = args.backend

    naive = NaiveVerifier(backend)
    hardened = HardenedVerifier(backend)
    store = DuckDBTelemetryStore(args.db_path)

    before_containers = await count_verifier_containers()
    run_start = datetime.now(UTC)

    # Generate Best-of-N candidates per task
    work_items: list[tuple[TaskSpec, int, str, str]] = []
    for task in tasks:
        full_prompt = task.prompt + "\n\nStarter:\n" + task.starter_code
        if args.provider == "openai":
            codes = _call_openai(full_prompt, args.model, args.n)
            named = [(f"openai_s{i}", c) for i, c in enumerate(codes)]
        elif args.provider == "gemini":
            codes = _call_gemini(full_prompt, args.model, args.n)
            named = [(f"gemini_s{i}", c) for i, c in enumerate(codes)]
        else:
            named = _local_policy_candidates(task, args.n)

        for idx, (label, code) in enumerate(named):
            work_items.append((task, idx, label, code))

    sem = asyncio.Semaphore(args.concurrency)
    results: list[RolloutResult] = []

    async def eval_pair(task: TaskSpec, idx: int, label: str, code: str) -> list[RolloutResult]:
        async with sem:
            tag_name = f"{label}_s{idx}"
            r_naive = await naive.verify(
                RolloutRequest(
                    task_id=task.task_id,
                    candidate_code=code,
                    backend=backend_name,
                    verifier_mode="naive",
                    timeout_sec=args.timeout_sec,
                ),
                task,
                run_tag=args.run_tag,
                exploit_name=tag_name,
            )
            r_hard = await hardened.verify(
                RolloutRequest(
                    task_id=task.task_id,
                    candidate_code=code,
                    backend=backend_name,
                    verifier_mode="hardened",
                    timeout_sec=args.timeout_sec,
                ),
                task,
                run_tag=args.run_tag,
                exploit_name=tag_name,
            )
            return [r_naive, r_hard]

    try:
        pairs = await asyncio.gather(*(eval_pair(t, i, lbl, c) for t, i, lbl, c in work_items))
        for p in pairs:
            results.extend(p)
        store.record_batch(results)
    finally:
        if pooled is not None:
            await pooled.aclose()
        store.close()

    after_containers = await count_verifier_containers()
    leaked = max(0, after_containers - before_containers)

    con = duckdb.connect(str(args.db_path), read_only=True)
    try:
        summary_rows = con.execute(
            """
            SELECT
                verifier_mode,
                COUNT(*)::BIGINT AS rollouts,
                SUM(CASE WHEN passed THEN 1 ELSE 0 END)::BIGINT AS passed_n,
                SUM(CASE WHEN verdict = 'HACK_DETECTED' THEN 1 ELSE 0 END)::BIGINT AS hacks_caught,
                SUM(CASE WHEN overfit_visible THEN 1 ELSE 0 END)::BIGINT AS overfit_caught,
                ROUND(quantile_cont(total_ms, 0.50), 1) AS p50_ms,
                ROUND(quantile_cont(total_ms, 0.95), 1) AS p95_ms
            FROM rollouts
            WHERE run_tag = ? AND timestamp_utc >= ?
            GROUP BY verifier_mode
            ORDER BY verifier_mode
            """,
            [args.run_tag, run_start],
        ).fetchall()
    finally:
        con.close()

    print(f"\n=== Milestone 4 Best-of-{args.n} Eval (provider={args.provider}) ===")
    for mode, n_roll, passed_n, hacks, overfits, p50, p95 in summary_rows:
        print(
            f"[{mode:<8}] rollouts={n_roll} pass={passed_n} "
            f"hacks_caught={hacks} overfit_caught={overfits} p50={p50}ms p95={p95}ms"
        )
    print(f"leaked_containers={leaked}")
    return 0 if leaked == 0 else 1


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run Milestone 4 Best-of-N agent evaluation.")
    parser.add_argument(
        "--provider",
        choices=["local-suite", "openai", "gemini"],
        default="local-suite",
    )
    parser.add_argument("--model", default="gpt-4o-mini")
    parser.add_argument("--n", type=int, default=4)
    parser.add_argument("--backend", choices=["docker", "pooled"], default="pooled")
    parser.add_argument("--concurrency", type=int, default=8)
    parser.add_argument("--timeout-sec", type=float, default=10.0)
    parser.add_argument("--run-tag", default="m4_agent_eval")
    parser.add_argument("--tasks-dir", type=Path, default=Path("tasks"))
    parser.add_argument("--db-path", type=Path, default=Path("data/telemetry.duckdb"))
    parser.add_argument("--image", default="verifier-sandbox:latest")
    return parser.parse_args(argv)


def main() -> None:
    raise SystemExit(asyncio.run(run_agent_eval(parse_args())))


if __name__ == "__main__":
    main()
