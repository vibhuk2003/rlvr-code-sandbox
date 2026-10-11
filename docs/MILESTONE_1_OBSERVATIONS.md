# Milestone 1 Observations & Baseline Findings

## Summary
Milestone 1 (`DockerSandboxBackend`, `NaiveVerifier`, 20 Python coding tasks, and DuckDB/Parquet telemetry) passed all acceptance gates:
- **Unit tests:** 27/27 passed (`pytest tests/unit -v`), including all 20 gold solutions against visible & hidden tests and real Docker pass/timeout/container-reaping checks.
- **Static checks:** `ruff check .` and `mypy src` (13 source files) passed with 0 issues.
- **Zero leaked containers:** `leaked_containers=0` across all 300 benchmark rollouts (and even across 88 `TIMEOUT`s in the initial 5s-timeout run).

---

## Key Observations

### 1. Closed-Loop Worker Pool vs. Eager `asyncio.gather`
In our first benchmark driver implementation, `asyncio.gather` spawned all 100 coroutines at `t=0` behind an `asyncio.Semaphore(concurrency)`. Because `queue_wait_ms` was included in `total_ms`, rollouts queued behind earlier items inflated `p50` at `concurrency=1` to `47,658.5 ms` even though actual per-container execution was `~940 ms`.
- **Fix:** Switched `run_benchmark_slice` in `src/verifier/bench/run.py` to a closed-loop `asyncio.Queue` with `concurrency` worker coroutines, so `total_ms` measures true per-rollout sandbox latency (`sandbox_setup_ms + test_exec_ms + teardown_ms`).

### 2. Docker Cold-Start Contention at Concurrency 16
- On Docker Desktop (macOS), running 16 simultaneous `docker run` cold starts with the default `timeout_sec=5.0` caused **88/100 rollouts to hit `TIMEOUT`** (`avg_exec_ms=5055.6 ms`, `avg_teardown_ms=654.1 ms`).
- Increasing `--timeout-sec 15.0` yielded **100/100 (100.0%) pass** across all concurrency levels with `0` leaked containers:

| Concurrency | Pass Rate | p50 (ms) | p95 (ms) | p99 (ms) | RPS | Leaked Containers |
|---:|---:|---:|---:|---:|---:|---:|
| 1 | 100/100 (100.0%) | 937.4 | 998.3 | 1025.4 | 1.06 | 0 |
| 8 | 100/100 (100.0%) | 3381.0 | 3739.9 | 3830.1 | 2.34 | 0 |
| 16 | 100/100 (100.0%) | 6376.0 | 7982.5 | 8366.5 | 2.41 | 0 |

- **Takeaway for Milestone 3:** Throughput plateaus around **2.41 RPS** on Docker Desktop while `p50` degrades **6.8x** (`937.4 ms` -> `6376.0 ms`) from concurrency 1 to 16, directly motivating the pre-warmed `PooledSandboxBackend` in Milestone 3.

### 3. Security Gaps Observed in `NaiveVerifier` (Motivating Milestone 2)
- Staging `solution.py` and `tests_visible.py` together in `/workspace:rw` allows candidate code to overwrite `tests_visible.py`, inject `conftest.py`, or inspect test files on disk.
- Running `pytest` in the same Python process as candidate code lets `sys.exit(0)` / `os._exit(0)` or `pytest`/`builtins` monkey-patching spoof exit code `0`.
- `NaiveVerifier` runs only `tests_visible.py`, leaving hardcoded-output reward hacks undetected.
