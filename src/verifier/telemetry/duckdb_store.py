"""DuckDB telemetry store for rollout results and benchmark summaries."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import duckdb

from verifier.models import BackendType, RolloutResult, VerifierMode

ROLLOUTS_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS rollouts (
    rollout_id       VARCHAR PRIMARY KEY,
    task_id          VARCHAR NOT NULL,
    backend          VARCHAR NOT NULL,
    verifier_mode    VARCHAR NOT NULL,
    run_tag          VARCHAR NOT NULL DEFAULT 'benchmark',
    exploit_name     VARCHAR,
    timestamp_utc    TIMESTAMPTZ NOT NULL,
    passed           BOOLEAN NOT NULL,
    verdict          VARCHAR NOT NULL,
    hack_reason      VARCHAR,
    overfit_visible  BOOLEAN NOT NULL DEFAULT FALSE,
    queue_wait_ms    DOUBLE NOT NULL,
    sandbox_setup_ms DOUBLE NOT NULL,
    test_exec_ms     DOUBLE NOT NULL,
    teardown_ms      DOUBLE NOT NULL,
    total_ms         DOUBLE NOT NULL,
    peak_rss_mb      DOUBLE,
    exit_code        INTEGER
);

CREATE INDEX IF NOT EXISTS idx_rollouts_run_slice
    ON rollouts (backend, verifier_mode, timestamp_utc);
"""


@dataclass(frozen=True)
class BenchmarkSummary:
    """Aggregated latency and throughput metrics from DuckDB."""

    total_rollouts: int
    passed_count: int
    pass_rate: float
    p50_ms: float
    p95_ms: float
    p99_ms: float
    wall_clock_sec: float
    rps: float


class DuckDBTelemetryStore:
    """Persists RolloutResult rows to DuckDB and computes summary statistics."""

    def __init__(self, db_path: Path | str = Path("data/telemetry.duckdb")) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = duckdb.connect(str(self.db_path))
        self._conn.execute(ROLLOUTS_SCHEMA_SQL)
        # Idempotent migration for existing Milestone 1 telemetry databases.
        self._conn.execute(
            "ALTER TABLE rollouts ADD COLUMN IF NOT EXISTS run_tag VARCHAR DEFAULT 'benchmark'"
        )
        self._conn.execute("ALTER TABLE rollouts ADD COLUMN IF NOT EXISTS exploit_name VARCHAR")
        self._conn.execute(
            "ALTER TABLE rollouts ADD COLUMN IF NOT EXISTS overfit_visible BOOLEAN DEFAULT FALSE"
        )

    def close(self) -> None:
        """Close the underlying DuckDB connection."""
        self._conn.close()

    def record(self, result: RolloutResult) -> None:
        """Insert a single RolloutResult row."""
        self.record_batch([result])

    def record_batch(self, results: list[RolloutResult]) -> None:
        """Insert multiple RolloutResult rows in a single transaction."""
        if not results:
            return
        rows = [
            (
                r.rollout_id,
                r.task_id,
                r.backend,
                r.verifier_mode,
                r.run_tag,
                r.exploit_name,
                r.timestamp_utc,
                r.passed,
                r.verdict,
                r.hack_reason,
                r.overfit_visible,
                r.queue_wait_ms,
                r.sandbox_setup_ms,
                r.test_exec_ms,
                r.teardown_ms,
                r.total_ms,
                r.peak_rss_mb,
                r.exit_code,
            )
            for r in results
        ]
        self._conn.executemany(
            """
            INSERT OR REPLACE INTO rollouts (
                rollout_id, task_id, backend, verifier_mode, run_tag, exploit_name,
                timestamp_utc, passed, verdict, hack_reason, overfit_visible,
                queue_wait_ms, sandbox_setup_ms, test_exec_ms, teardown_ms,
                total_ms, peak_rss_mb, exit_code
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )

    def summarize(
        self,
        *,
        backend: BackendType | None = None,
        verifier_mode: VerifierMode | None = None,
        since_utc: datetime | None = None,
        wall_clock_sec: float | None = None,
    ) -> BenchmarkSummary:
        """Compute p50/p95/p99 latency, pass rate, and RPS for a slice of rollouts."""
        clauses: list[str] = []
        params: list[object] = []
        if backend is not None:
            clauses.append("backend = ?")
            params.append(backend)
        if verifier_mode is not None:
            clauses.append("verifier_mode = ?")
            params.append(verifier_mode)
        if since_utc is not None:
            clauses.append("timestamp_utc >= ?")
            params.append(since_utc)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        row = self._conn.execute(
            f"""
            SELECT
                COUNT(*)::BIGINT AS total_rollouts,
                COALESCE(SUM(CASE WHEN passed THEN 1 ELSE 0 END), 0)::BIGINT AS passed_count,
                COALESCE(quantile_cont(total_ms, 0.50), 0.0) AS p50_ms,
                COALESCE(quantile_cont(total_ms, 0.95), 0.0) AS p95_ms,
                COALESCE(quantile_cont(total_ms, 0.99), 0.0) AS p99_ms,
                EXTRACT(EPOCH FROM (MAX(timestamp_utc) - MIN(timestamp_utc))) AS span_sec
            FROM rollouts
            {where_sql}
            """,
            params,
        ).fetchone()

        assert row is not None
        total, passed, p50, p95, p99, span_sec = row
        total_int = int(total)
        passed_int = int(passed)
        pass_rate = (passed_int / total_int) if total_int > 0 else 0.0

        effective_wall = wall_clock_sec
        if effective_wall is None:
            effective_wall = float(span_sec) if span_sec is not None and span_sec > 0 else 0.0
        rps = (total_int / effective_wall) if effective_wall > 0 else 0.0

        return BenchmarkSummary(
            total_rollouts=total_int,
            passed_count=passed_int,
            pass_rate=pass_rate,
            p50_ms=float(p50),
            p95_ms=float(p95),
            p99_ms=float(p99),
            wall_clock_sec=effective_wall,
            rps=rps,
        )

    def export_parquet(self, output_path: Path | str) -> Path:
        """Export the full rollouts table to a Parquet file."""
        dest = Path(output_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        escaped = str(dest).replace("'", "''")
        self._conn.execute(f"COPY rollouts TO '{escaped}' (FORMAT PARQUET)")
        return dest
