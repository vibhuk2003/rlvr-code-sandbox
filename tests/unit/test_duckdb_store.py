"""Unit tests for DuckDBTelemetryStore."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from verifier.models import RolloutResult
from verifier.telemetry.duckdb_store import DuckDBTelemetryStore


def test_duckdb_record_and_summarize(tmp_path: Path) -> None:
    db_path = tmp_path / "telemetry.duckdb"
    store = DuckDBTelemetryStore(db_path)
    base_time = datetime(2026, 1, 1, tzinfo=UTC)

    rows = [
        RolloutResult(
            rollout_id=f"r-{i}",
            task_id="01_two_sum",
            backend="docker",
            verifier_mode="naive",
            timestamp_utc=base_time + timedelta(seconds=i),
            passed=(i < 9),
            verdict="PASS" if i < 9 else "FAIL",
            total_ms=float((i + 1) * 10),
            exit_code=0 if i < 9 else 1,
        )
        for i in range(10)
    ]
    store.record_batch(rows)

    summary = store.summarize(backend="docker", verifier_mode="naive", wall_clock_sec=2.0)
    assert summary.total_rollouts == 10
    assert summary.passed_count == 9
    assert summary.pass_rate == 0.9
    assert summary.p50_ms == 55.0
    assert summary.p95_ms >= 90.0
    assert summary.rps == 5.0

    parquet_path = store.export_parquet(tmp_path / "out.parquet")
    assert parquet_path.is_file()
    store.close()
