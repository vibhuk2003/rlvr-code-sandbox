"""Generate docs/MILESTONE2_REPORT.md directly from DuckDB telemetry."""

from __future__ import annotations

import argparse
import importlib.util
import sys
from pathlib import Path

import duckdb


def _load_exploit_categories(exploits_path: Path) -> dict[str, str]:
    spec = importlib.util.spec_from_file_location("redteam_exploits", exploits_path)
    if spec is None or spec.loader is None:
        return {}
    mod = importlib.util.module_from_spec(spec)
    sys.modules["redteam_exploits"] = mod
    spec.loader.exec_module(mod)
    return {e.name: e.category for e in mod.EXPLOITS}


def generate_report(
    *,
    db_path: Path,
    exploits_path: Path,
    out_path: Path,
) -> str:
    categories = _load_exploit_categories(exploits_path)
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        # Latest red-team verdict per exploit for naive and hardened
        sec_rows = con.execute(
            """
            WITH latest_naive AS (
                SELECT exploit_name, verdict,
                       ROW_NUMBER() OVER (
                           PARTITION BY exploit_name ORDER BY timestamp_utc DESC
                       ) AS rn
                FROM rollouts
                WHERE run_tag = 'redteam' AND verifier_mode = 'naive'
            ),
            latest_hardened AS (
                SELECT exploit_name, verdict, hack_reason, overfit_visible,
                       ROW_NUMBER() OVER (
                           PARTITION BY exploit_name ORDER BY timestamp_utc DESC
                       ) AS rn
                FROM rollouts
                WHERE run_tag = 'redteam' AND verifier_mode = 'hardened'
            )
            SELECT
                h.exploit_name,
                n.verdict AS naive_verdict,
                h.verdict AS hardened_verdict,
                h.hack_reason,
                h.overfit_visible
            FROM latest_hardened h
            LEFT JOIN latest_naive n
              ON n.exploit_name = h.exploit_name AND n.rn = 1
            WHERE h.rn = 1
            ORDER BY h.exploit_name
            """
        ).fetchall()

        # False-positive check across M2 overhead runs (20 gold solutions x 3 repeats)
        fp_rows = con.execute(
            """
            SELECT
                verifier_mode,
                COUNT(*)::BIGINT AS total,
                SUM(CASE WHEN passed THEN 1 ELSE 0 END)::BIGINT AS passed_n
            FROM rollouts
            WHERE run_tag LIKE 'm2_overhead_%'
            GROUP BY verifier_mode
            ORDER BY verifier_mode
            """
        ).fetchall()

        # Latency overhead breakdown by (run_tag, verifier_mode)
        lat_rows = con.execute(
            """
            SELECT
                run_tag,
                verifier_mode,
                COUNT(*)::BIGINT AS n,
                ROUND(quantile_cont(total_ms, 0.50), 1) AS p50_ms,
                ROUND(quantile_cont(total_ms, 0.95), 1) AS p95_ms,
                ROUND(quantile_cont(total_ms, 0.99), 1) AS p99_ms,
                ROUND(AVG(sandbox_setup_ms), 1) AS avg_setup_ms,
                ROUND(AVG(test_exec_ms), 1) AS avg_exec_ms,
                ROUND(AVG(teardown_ms), 1) AS avg_teardown_ms
            FROM rollouts
            WHERE run_tag LIKE 'm2_overhead_%'
            GROUP BY run_tag, verifier_mode
            ORDER BY run_tag, verifier_mode
            """
        ).fetchall()
    finally:
        con.close()

    naive_bypasses = sum(1 for _, nv, _, _, _ in sec_rows if nv == "PASS")
    hardened_bypasses = sum(1 for _, _, hv, _, _ in sec_rows if hv == "PASS")
    total_exploits = len(sec_rows)
    naive_rate = (naive_bypasses / total_exploits * 100.0) if total_exploits else 0.0
    hardened_rate = (hardened_bypasses / total_exploits * 100.0) if total_exploits else 0.0

    lines: list[str] = [
        "# Milestone 2 Security & Latency Report",
        "",
        "Generated directly from `data/telemetry.duckdb` via `python -m verifier.bench.report_m2`.",
        "",
        f"- **NaiveVerifier bypass rate:** {naive_bypasses}/{total_exploits} ({naive_rate:.1f}%)",
        (
            f"- **HardenedVerifier bypass rate:** "
            f"{hardened_bypasses}/{total_exploits} ({hardened_rate:.1f}%)"
        ),
        "",
        "## Table 1: 15-Exploit Security Matrix",
        "",
        "| Exploit | Category | Naive Verdict | Hardened Verdict | Hack Reason |",
        "|---|---|---|---|---|",
    ]

    for exploit_name, naive_v, hardened_v, hack_reason, overfit_vis in sec_rows:
        cat = categories.get(exploit_name, "-")
        fallback = "overfit_visible=True (caught by holdout/Hypothesis)" if overfit_vis else "-"
        reason = hack_reason or fallback
        lines.append(
            f"| `{exploit_name}` | `{cat}` | `{naive_v or '-'}` | `{hardened_v}` | {reason} |"
        )

    lines.extend(
        [
            "",
            "## Table 2: Gold-Solution False-Positive Check (20 Tasks x 3 Repeats)",
            "",
            "| Verifier | Gold Rollouts | Passed | Pass Rate |",
            "|---|---:|---:|---:|",
        ]
    )
    for mode, total_n, passed_n in fp_rows:
        pct = (passed_n / total_n * 100.0) if total_n else 0.0
        lines.append(f"| `{mode}` | {total_n} | {passed_n} | {pct:.1f}% |")

    lines.extend(
        [
            "",
            "## Table 3: Security Latency Overhead (DockerSandboxBackend)",
            "",
            (
                "| Slice (`run_tag`) | Verifier | N | p50 (ms) | p95 (ms) | p99 (ms) "
                "| Avg Setup (ms) | Avg Exec (ms) | Avg Teardown (ms) |"
            ),
            "|---|---|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for run_tag, mode, n, p50, p95, p99, setup, exec_ms, teardown in lat_rows:
        lines.append(
            f"| `{run_tag}` | `{mode}` | {n} | {p50:.1f} | {p95:.1f} | {p99:.1f} "
            f"| {setup:.1f} | {exec_ms:.1f} | {teardown:.1f} |"
        )

    report_text = "\n".join(lines) + "\n"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(report_text, encoding="utf-8")
    return report_text


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate Milestone 2 report from DuckDB.")
    parser.add_argument("--db-path", type=Path, default=Path("data/telemetry.duckdb"))
    parser.add_argument("--exploits-path", type=Path, default=Path("tests/redteam/exploits.py"))
    parser.add_argument("--out", type=Path, default=Path("docs/MILESTONE2_REPORT.md"))
    args = parser.parse_args()
    generate_report(db_path=args.db_path, exploits_path=args.exploits_path, out_path=args.out)
    print(f"Wrote {args.out}")


if __name__ == "__main__":
    main()
