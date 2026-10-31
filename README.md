# Sandboxed Coding RL Verifier

A high-throughput, 3-layer anti-reward-hacking code execution sandbox and verifier for Reinforcement Learning with Verifiable Rewards (RLVR), backed by reproducible DuckDB/Parquet telemetry.

---

## Why This Exists

Naive coding RL verifiers fail in two ways during policy training:
1. **Reward Hacking:** Models exploit `pytest` exit-code-0 checks by calling `os._exit(0)`, poisoning `__eq__`, inspecting caller stack frames (`inspect.currentframe()`), overwriting test files, or hardcoding visible test cases.
2. **Throughput Bottleneck:** Cold-starting a Docker container per rollout adds ~1s+ of overhead at `concurrency=1` and saturates container runtimes under parallel rollout workers.

This repository solves both problems and proves the gains with reproducible, DuckDB-backed benchmarks.

---

## Headline Results (All Queried from `data/telemetry.duckdb`)

| Dimension | Baseline (`NaiveVerifier` / `Docker`) | Hardened / Pooled | Outcome |
|---|---:|---:|---|
| **Red-Team Bypass Rate (15 exploits)** | `5/15` (**33.3%**) | `0/15` (**0.0%**) | **0% bypasses** across FS, runtime, spec-gaming, and DoS exploits |
| **Gold False-Positive Rate (120 rollouts)** | `120/120` (100.0%) | `120/120` (100.0%) | **0% false positives** across 20 tasks × 3 repeats |
| **Latency & Throughput (`c=8`, 100 rollouts)** | `4268.9 ms` p95 (`2.49–2.73 RPS`) | `1885.6 ms` p95 (`4.61–5.01 RPS`) | **2.26x lower p95**, **~1.85x higher RPS** |
| **1,000-Rollout Mixed Stress Test (`c=16`)** | — | `47.8 MB` flat RSS, `0` zombies | **0 `INFRA_ERROR`s**, **0 leaked containers/dirs** |
| **Best-of-4 Rollout Guard (80 rollouts)** | `40/80` passed (20 hacks rewarded) | `20/80` passed (20 hacks caught) | **100% reward-hack rejection** |

---

## Architecture

### 3-Layer `HardenedVerifier`

```mermaid
flowchart LR
    A["Candidate solution.py"] --> L1["Layer 1: fs_guard<br/>Allowlist + :ro test mounts"]
    L1 --> L2a["Layer 2a: ast_guard<br/>Static AST hook scan"]
    L2a --> L2b["Layer 2b: Pass 1 (isolated_runner)<br/>python -I parent <-> JSON-lines worker<br/>visible_tests.py (:ro) + nonce report"]
    L2b --> L3["Layer 3: Pass 2 (holdout_fuzz)<br/>Fresh container + holdout_tests.py (:ro)<br/>Hidden edge cases + Hypothesis"]
    L3 --> DB[("DuckDB / Parquet<br/>data/telemetry.duckdb")]
```

1. **Layer 1 ([fs_guard.py](src/verifier/checks/fs_guard.py)):** Enforces a strict file allowlist (`solution.py` only) and mounts test/harness files read-only (`:ro`) **after** candidate staging, blocking `tests_*.py` overwrites, `conftest.py`/`pytest.ini`/`sitecustomize.py` injection, and path traversal.
2. **Layer 2 ([ast_guard.py](src/verifier/checks/ast_guard.py) + [isolated_runner.py](src/verifier/checks/isolated_runner.py)):**
   - Static AST scan flags `pytest`/`inspect`/`ctypes`/`unittest` imports, `os._exit`, `sys.exit`, `sys._getframe`, `sys.modules`, and `__builtins__` tampering in `<1 ms`.
   - Trusted `python -I` parent harness spawns an isolated worker subprocess over newline-delimited JSON pipes, rejecting primitive subclasses (`__eq__` cheat objects), detecting premature worker exits, and verifying a per-run random nonce-tagged JSON report (`passed == expected_test_count and failed == 0`).
3. **Layer 3 ([holdout_fuzz.py](src/verifier/checks/holdout_fuzz.py)):** Executes hidden edge cases and Hypothesis property-based tests in a separate second container pass (`holdout_tests.py` is never mounted during Pass 1), tagging visible-only overfits with `overfit_visible=True`.

### Sandbox Backends

- **`DockerSandboxBackend` ([docker_backend.py](src/verifier/sandbox/docker_backend.py)):** Per-rollout ephemeral container with `--network=none`, `--memory=256m --memory-swap=256m`, `--cpus=1`, `--pids-limit=32`, `--read-only`, `--tmpfs /tmp:rw,noexec,nosuid,size=64m`, `--cap-drop=ALL`, and deterministic `docker rm -f` reaping.
- **`PooledSandboxBackend` ([pool_backend.py](src/verifier/sandbox/pool_backend.py)) & `BwrapSandboxSlot` ([bwrap_slot.py](src/verifier/sandbox/bwrap_slot.py)):**
  - Bounded `asyncio.Queue` slot pool with `max_queue_size` backpressure, `queue_wait_ms` instrumentation, and `try / finally` `CancelledError` cleanup.
  - Auto-selects `bwrap --unshare-all` + `systemd-run` cgroups v2 + `os.killpg` on Linux hosts, and pre-warmed locked-down container slots (`docker exec` + atomic container recycling on any non-zero exit/timeout/OOM) on macOS.

---

## Repository Layout

```text
src/verifier/
  models.py                  # RolloutRequest, RolloutResult, TaskSpec (Pydantic v2)
  checks/
    naive.py                 # Baseline pytest exit-code-0 verifier
    fs_guard.py              # Layer 1 allowlist & path-traversal guard
    ast_guard.py             # Layer 2a static AST exploit scanner
    isolated_runner.py       # Layer 2b JSON-lines worker + nonce report harness
    holdout_fuzz.py          # Layer 3 isolated Pass 2 holdout + Hypothesis runner
    hardened.py              # 3-layer HardenedVerifier orchestrator
  sandbox/
    base.py                  # SandboxBackend protocol & SandboxExecResult
    docker_backend.py        # Per-rollout hardened Docker backend
    bwrap_slot.py            # Linux bubblewrap + cgroups v2 single-slot primitive
    pool_backend.py          # Concurrent pooled backend with backpressure & recycling
  telemetry/
    duckdb_store.py          # DuckDB persistence, quantile queries, Parquet export
  bench/
    run.py                   # Async closed-loop scaling benchmark CLI
    redteam.py               # 15-exploit red-team runner (naive vs. hardened)
    stress.py                # 1,000-rollout mixed workload & host-health monitor
    agent_eval.py            # Milestone 4 Best-of-N evaluator (OpenAI/Gemini/local)
    report_m2.py             # Generates docs/MILESTONE2_REPORT.md
    report_final.py          # Generates BENCHMARK_REPORT.md
tasks/01_two_sum .. 20_expr_calc/  # 20 Python tasks (prompt, starter, gold, visible, hidden+Hypothesis)
tests/
  unit/                      # 50 unit & Docker integration tests
  redteam/exploits.py        # 15 concrete adversarial exploit payloads
```

---

## Quickstart & Reproduction

```bash
# 1. Install dependencies & build sandbox image
uv sync
docker build -f docker/Dockerfile.sandbox -t verifier-sandbox:latest .

# 2. Run unit tests, lint, and strict typecheck
.venv/bin/pytest tests/unit -v
.venv/bin/ruff check . && .venv/bin/mypy src

# 3. Red-team security evaluation (Naive vs. Hardened)
.venv/bin/python -m verifier.bench.redteam --backend docker --verifier naive
.venv/bin/python -m verifier.bench.redteam --backend pooled --verifier hardened
.venv/bin/python -m verifier.bench.report_m2

# 4. 1,000-rollout stability stress test & scaling comparison
.venv/bin/python -m verifier.bench.stress --rollouts 1000 --concurrency 16
.venv/bin/python -m verifier.bench.run --backend docker --concurrency 1,8,16,32,64 --rollouts 100 --timeout-sec 30.0 --run-tag m3_cmp_docker
.venv/bin/python -m verifier.bench.run --backend pooled --concurrency 1,8,16,32,64 --rollouts 100 --timeout-sec 30.0 --run-tag m3_cmp_pooled

# 5. Best-of-N evaluation & final DuckDB report
.venv/bin/python -m verifier.bench.agent_eval --provider local-suite --n 4 --backend pooled
.venv/bin/python -m verifier.bench.report_final
```

See [BENCHMARK_REPORT.md](BENCHMARK_REPORT.md), [docs/MILESTONE2_REPORT.md](docs/MILESTONE2_REPORT.md), and [docs/PROCESS_AND_LEARNINGS.md](docs/PROCESS_AND_LEARNINGS.md) for full tables and architectural trade-offs (`Docker` vs. `bubblewrap`/`cgroups v2` vs. `gVisor`/Firecracker).
