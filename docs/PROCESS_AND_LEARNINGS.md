# Engineering Process & Learnings (Milestones 1–4)

## Milestone 1: Clean MVP & Baseline Benchmark
- **What we built:** `DockerSandboxBackend` (`--network=none`, `--memory=256m`, `--memory-swap=256m`, `--cpus=1`, `--pids-limit=32`, `--read-only` rootfs, `--tmpfs /tmp`), `NaiveVerifier`, 20 self-contained Python coding tasks, and `DuckDBTelemetryStore` (`data/telemetry.duckdb`).
- **Key learnings:**
  1. **Closed-loop queue vs. eager `asyncio.gather`:** Spawning 100 coroutines at `t=0` behind a semaphore inflated `queue_wait_ms` and skewed `p50` to `47.6s` at `c=1`. Switching to a closed-loop `asyncio.Queue` worker pool isolated true per-rollout sandbox latency (`937.4ms` p50).
  2. **Docker cold-start wall:** Per-rollout container creation saturated Docker Desktop at `c=16` (`88/100` timeouts at 5.0s; plateauing around `~2.4 RPS` even with higher timeouts).

## Milestone 2: Red-Team Exploit Suite & 3-Layer Hardened Verifier
- **What we built:** 15-exploit red-team suite (`tests/redteam/exploits.py`), Layer 1 `fs_guard` + `:ro` test mounts, Layer 2 `ast_guard` + `isolated_runner` (`python -I` parent + JSON-lines worker subprocess + nonce-tagged reports), Layer 3 `holdout_fuzz` with Hypothesis property tests across all 20 tasks, and `report_m2.py`.
- **Key learnings:**
  1. **Exit-code-0 trust is fatal:** `NaiveVerifier` suffered a **33.3% bypass rate (5/15)** from `os._exit(0)`, `inspect.currentframe()`, `__eq__` cheat objects, and visible-test hardcoding.
  2. **Defense in depth stops 15/15 (0.0% bypass, 0% gold false positives):** Static AST checks block trivial hooks in `<1ms`, process-isolated JSON-lines RPC strips `__eq__` poisoning and catches premature worker exits, and separate Pass 2 `:ro` holdout+Hypothesis runs catch overfitting (`overfit_visible=True`).

## Milestone 3: High-Throughput Pooled Sandbox & 1,000-Rollout Stress Test
- **What we built:** `BwrapSandboxSlot` (Linux `bwrap --unshare-all` + `systemd-run` cgroups v2 + `os.killpg`), `PooledSandboxBackend` with pre-warmed container slots on macOS, bounded `max_queue_size` backpressure, `CancelledError` cleanup, and `stress.py`.
- **Key learnings:**
  1. **OOM killing PID 1 inside a warm slot:** When a memory bomb killed PID 1 (`sleep infinity`) of a slot container, `docker exec` returned exit `1` instead of `137`. Recycling slots on **any** non-zero `docker exec` exit code (and classifying worker `-9`/`137` as `OOM`) eliminated all `INFRA_ERROR`s across 1,000 mixed rollouts (`47.8MB` flat orchestrator RSS, `0` zombies, `0` leaked containers).
  2. **Peak pooled throughput:** At `c=8`, `PooledSandboxBackend` reached **4.61 RPS** (`1.89s` p95) vs. Docker's **2.49 RPS** (`4.27s` p95).

## Milestone 4: Best-of-N Evaluation & Final Engineering Report
- **What we built:** `agent_eval.py` (Best-of-N across all 20 tasks comparing `NaiveVerifier` vs. `HardenedVerifier`) and `report_final.py` generating `BENCHMARK_REPORT.md` directly from DuckDB.
- **Key learnings:** Across 80 Best-of-4 rollouts, `NaiveVerifier` falsely rewarded **20 hacked/overfit rollouts** (`40` passes), while `HardenedVerifier` passed **strictly the 20 legitimate gold solutions** (`hacks_caught=20`, `overfit_caught=1`, `0` leaked containers).
