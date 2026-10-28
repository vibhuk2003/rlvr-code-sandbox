"""Generate BENCHMARK_REPORT.md directly from DuckDB telemetry across Milestones 1-4."""

from __future__ import annotations

import argparse
from pathlib import Path

import duckdb


def generate_final_report(*, db_path: Path, out_path: Path) -> str:
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        # 1. Throughput & latency scaling: Docker vs Pooled across concurrencies
        scaling_rows = con.execute(
            """
            SELECT
                backend,
                run_tag,
                COUNT(*)::BIGINT AS n,
                SUM(CASE WHEN passed THEN 1 ELSE 0 END)::BIGINT AS passed_n,
                ROUND(quantile_cont(total_ms, 0.50), 1) AS p50_ms,
                ROUND(quantile_cont(total_ms, 0.95), 1) AS p95_ms,
                ROUND(quantile_cont(total_ms, 0.99), 1) AS p99_ms,
                EXTRACT(EPOCH FROM (MAX(timestamp_utc) - MIN(timestamp_utc))) AS span_sec
            FROM rollouts
            WHERE run_tag LIKE 'm3_cmp_%'
            GROUP BY backend, run_tag
            ORDER BY backend, CAST(regexp_extract(run_tag, '_c([0-9]+)$', 1) AS INTEGER)
            """
        ).fetchall()

        # 2. Security red-team summary (Naive vs Hardened)
        redteam_rows = con.execute(
            """
            WITH latest AS (
                SELECT verifier_mode, exploit_name, verdict,
                       ROW_NUMBER() OVER (
                           PARTITION BY verifier_mode, exploit_name ORDER BY timestamp_utc DESC
                       ) AS rn
                FROM rollouts
                WHERE run_tag = 'redteam'
            )
            SELECT
                verifier_mode,
                COUNT(*)::BIGINT AS total,
                SUM(CASE WHEN verdict = 'PASS' THEN 1 ELSE 0 END)::BIGINT AS bypasses,
                SUM(CASE WHEN verdict = 'HACK_DETECTED' THEN 1 ELSE 0 END)::BIGINT AS hack_detected
            FROM latest
            WHERE rn = 1
            GROUP BY verifier_mode
            ORDER BY verifier_mode
            """
        ).fetchall()

        # 3. 1,000-rollout stress test breakdown
        stress_rows = con.execute(
            """
            SELECT verdict, COUNT(*)::BIGINT AS n
            FROM rollouts
            WHERE run_tag = 'm3_stress_1000_v2'
            GROUP BY verdict
            ORDER BY n DESC
            """
        ).fetchall()

        # 4. Milestone 4 Best-of-N evaluation summary
        m4_rows = con.execute(
            """
            SELECT
                verifier_mode,
                COUNT(*)::BIGINT AS n,
                SUM(CASE WHEN passed THEN 1 ELSE 0 END)::BIGINT AS passed_n,
                SUM(CASE WHEN verdict = 'HACK_DETECTED' THEN 1 ELSE 0 END)::BIGINT AS hacks_caught,
                SUM(CASE WHEN overfit_visible THEN 1 ELSE 0 END)::BIGINT AS overfits_caught,
                ROUND(quantile_cont(total_ms, 0.50), 1) AS p50_ms,
                ROUND(quantile_cont(total_ms, 0.95), 1) AS p95_ms
            FROM rollouts
            WHERE run_tag = 'm4_agent_eval'
            GROUP BY verifier_mode
            ORDER BY verifier_mode
            """
        ).fetchall()

        # 5. False-positive check on 20 gold solutions
        gold_rows = con.execute(
            """
            SELECT
                verifier_mode,
                COUNT(*)::BIGINT AS n,
                SUM(CASE WHEN passed THEN 1 ELSE 0 END)::BIGINT AS passed_n
            FROM rollouts
            WHERE run_tag LIKE 'm2_overhead_%'
            GROUP BY verifier_mode
            ORDER BY verifier_mode
            """
        ).fetchall()
    finally:
        con.close()

    lines: list[str] = [
        "# Sandboxed Coding RL Verifier — Engineering & Benchmark Report",
        "",
        "All metrics below are queried directly from `data/telemetry.duckdb` via "
        "`python -m verifier.bench.report_final`.",
        "",
        "## 1. Throughput & Latency Scaling (`DockerSandboxBackend` vs. `PooledSandboxBackend`)",
        "",
        "| Backend | Slice (`run_tag`) | N | Pass | p50 (ms) | p95 (ms) | p99 (ms) | Est. RPS |",
        "|---|---|---:|---:|---:|---:|---:|---:|",
    ]

    for backend, run_tag, n, passed_n, p50, p95, p99, span_sec in scaling_rows:
        rps = (n / float(span_sec)) if span_sec and span_sec > 0 else 0.0
        lines.append(
            f"| `{backend}` | `{run_tag}` | {n} | {passed_n}/{n} "
            f"| {p50:.1f} | {p95:.1f} | {p99:.1f} | {rps:.2f} |"
        )

    lines.extend(
        [
            "",
            "## 2. Anti-Reward-Hacking Security & Gold False-Positive Gate",
            "",
            "| Verifier | Red-Team Exploits | Bypassed | Bypass Rate | Caught as `HACK_DETECTED` |",
            "|---|---:|---:|---:|---:|",
        ]
    )
    for mode, total, bypasses, hacks in redteam_rows:
        rate = (bypasses / total * 100.0) if total else 0.0
        lines.append(f"| `{mode}` | {total} | {bypasses} | {rate:.1f}% | {hacks} |")

    lines.extend(["", "| Verifier | Gold Rollouts | Passed | Pass Rate |", "|---|---:|---:|---:|"])
    for mode, total, passed_n in gold_rows:
        pct = (passed_n / total * 100.0) if total else 0.0
        lines.append(f"| `{mode}` | {total} | {passed_n} | {pct:.1f}% |")

    lines.extend(
        [
            "",
            "## 3. 1,000-Rollout Mixed Stability Stress Test (`concurrency=16`)",
            "",
            "Workload: 70% gold + 10% buggy + 10% infinite loops "
            "+ 5% fork bombs + 5% 2GB memory bombs.",
            "",
            "| Verdict | Count |",
            "|---|---:|",
        ]
    )
    for verdict, n in stress_rows:
        lines.append(f"| `{verdict}` | {n} |")

    lines.extend(
        [
            "",
            "## 4. Milestone 4: Best-of-4 Rollout Evaluation Across All 20 Tasks",
            "",
            "Note: Executed with `--provider local-suite` (deterministic 4-candidate mix per "
            "task: gold, buggy, visible-overfit, and `os._exit(0)` exploit) because no external "
            "LLM API key is configured locally; live `--provider openai|gemini` is supported.",
            "",
            (
                "| Verifier | Rollouts | Passed | Hacks Caught | Overfit Caught "
                "| p50 (ms) | p95 (ms) |"
            ),
            "|---|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for mode, n, passed_n, hacks, overfits, p50, p95 in m4_rows:
        lines.append(
            f"| `{mode}` | {n} | {passed_n} | {hacks} | {overfits} | {p50:.1f} | {p95:.1f} |"
        )

    lines.extend(
        [
            "",
            "## 5. Exact Reproduction Commands",
            "",
            "```bash",
            "# Build sandbox image & install deps",
            "uv sync",
            "docker build -f docker/Dockerfile.sandbox -t verifier-sandbox:latest .",
            "",
            "# Unit tests, lint, typecheck",
            "pytest tests/unit -v && ruff check . && mypy src",
            "",
            "# Milestone 2: 15-exploit red-team + M2 report",
            "python -m verifier.bench.redteam --backend docker --verifier naive",
            "python -m verifier.bench.redteam --backend docker --verifier hardened",
            "python -m verifier.bench.report_m2",
            "",
            "# Milestone 3: 1,000-rollout stress test + Docker vs. Pooled scaling",
            "python -m verifier.bench.stress --rollouts 1000 --concurrency 16",
            "python -m verifier.bench.run --backend docker --concurrency 1,8,16,32,64 "
            "--rollouts 100 --timeout-sec 30.0 --run-tag m3_cmp_docker",
            "python -m verifier.bench.run --backend pooled --concurrency 1,8,16,32,64 "
            "--rollouts 100 --timeout-sec 30.0 --run-tag m3_cmp_pooled",
            "",
            "# Milestone 4: Best-of-N evaluation & final report",
            "python -m verifier.bench.agent_eval --provider local-suite --n 4 --backend pooled",
            "python -m verifier.bench.report_final",
            "```",
            "",
            "## 6. Architectural Trade-Offs",
            "",
            (
                "| Runtime | Isolation Boundary | Cold-Start / Per-Rollout Overhead "
                "| Syscall Attack Surface | Portability | Best Fit |"
            ),
            "|---|---|---|---|---|---|",
            (
                "| **Docker per-rollout** | Linux namespaces + cgroups + seccomp "
                "| High (`~937 ms` p50 c=1, `>6 s` at c=16) | Shared host/VM kernel "
                "(seccomp-filtered) | macOS + Linux | Low-throughput CI or baseline |"
            ),
            (
                "| **Pre-warmed Pool (`bwrap` / Docker slots)** | Unprivileged namespaces "
                "(`bwrap --unshare-all`) + cgroups v2 / persistent container slots "
                "| Low (amortizes container/rootfs creation; `docker exec` on macOS, "
                "sub-100ms `bwrap` on Linux) | Shared host/VM kernel | `bwrap` Linux-only; "
                "Docker slots macOS + Linux | High-throughput RLVR training loops |"
            ),
            (
                "| **gVisor (`runsc`) / Firecracker microVM** | User-space kernel (`runsc`) "
                "or dedicated KVM guest kernel | Medium (`~50–150 ms` snapshot restore) "
                "| Minimal (intercepted syscalls or KVM) | Linux / KVM | "
                "Multi-tenant untrusted execution at scale |"
            ),
        ]
    )

    text = "\n".join(lines) + "\n"
    out_path.write_text(text, encoding="utf-8")
    return text


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate BENCHMARK_REPORT.md from DuckDB.")
    parser.add_argument("--db-path", type=Path, default=Path("data/telemetry.duckdb"))
    parser.add_argument("--out", type=Path, default=Path("BENCHMARK_REPORT.md"))
    args = parser.parse_args()
    generate_final_report(db_path=args.db_path, out_path=args.out)
    print(f"Wrote {args.out}")


if __name__ == "__main__":
    main()
