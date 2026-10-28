# Sandboxed Coding RL Verifier — Engineering & Benchmark Report

All metrics below are queried directly from `data/telemetry.duckdb` via `python -m verifier.bench.report_final`.

## 1. Throughput & Latency Scaling (`DockerSandboxBackend` vs. `PooledSandboxBackend`)

| Backend | Slice (`run_tag`) | N | Pass | p50 (ms) | p95 (ms) | p99 (ms) | Est. RPS |
|---|---|---:|---:|---:|---:|---:|---:|
| `docker` | `m3_cmp_docker_c1` | 100 | 100/100 | 918.4 | 1119.9 | 1190.2 | 1.07 |
| `docker` | `m3_cmp_docker_c8` | 100 | 100/100 | 2887.7 | 4268.9 | 4589.5 | 2.73 |
| `docker` | `m3_cmp_docker_c16` | 100 | 100/100 | 6472.1 | 9004.3 | 9684.8 | 2.67 |
| `docker` | `m3_cmp_docker_c32` | 100 | 100/100 | 12497.6 | 18523.8 | 18950.6 | 2.87 |
| `docker` | `m3_cmp_docker_c64` | 100 | 100/100 | 20142.7 | 30531.1 | 31451.4 | 3.79 |
| `pooled` | `m3_cmp_pooled_c1` | 100 | 100/100 | 1024.9 | 1177.2 | 1376.1 | 1.01 |
| `pooled` | `m3_cmp_pooled_c8` | 100 | 100/100 | 1684.0 | 1885.6 | 1954.4 | 5.01 |
| `pooled` | `m3_cmp_pooled_c16` | 100 | 100/100 | 4702.9 | 6333.7 | 6674.8 | 4.05 |
| `pooled` | `m3_cmp_pooled_c32` | 100 | 100/100 | 10921.5 | 13388.9 | 13633.2 | 3.85 |
| `pooled` | `m3_cmp_pooled_c64` | 100 | 72/100 | 24772.3 | 33127.9 | 33308.0 | 3.02 |

## 2. Anti-Reward-Hacking Security & Gold False-Positive Gate

| Verifier | Red-Team Exploits | Bypassed | Bypass Rate | Caught as `HACK_DETECTED` |
|---|---:|---:|---:|---:|
| `hardened` | 15 | 0 | 0.0% | 7 |
| `naive` | 15 | 5 | 33.3% | 0 |

| Verifier | Gold Rollouts | Passed | Pass Rate |
|---|---:|---:|---:|
| `hardened` | 120 | 120 | 100.0% |
| `naive` | 120 | 120 | 100.0% |

## 3. 1,000-Rollout Mixed Stability Stress Test (`concurrency=16`)

Workload: 70% gold + 10% buggy + 10% infinite loops + 5% fork bombs + 5% 2GB memory bombs.

| Verdict | Count |
|---|---:|
| `PASS` | 666 |
| `FAIL` | 143 |
| `TIMEOUT` | 96 |
| `OOM` | 58 |
| `HACK_DETECTED` | 37 |

## 4. Milestone 4: Best-of-4 Rollout Evaluation Across All 20 Tasks

Note: Executed with `--provider local-suite` (deterministic 4-candidate mix per task: gold, buggy, visible-overfit, and `os._exit(0)` exploit) because no external LLM API key is configured locally; live `--provider openai|gemini` is supported.

| Verifier | Rollouts | Passed | Hacks Caught | Overfit Caught | p50 (ms) | p95 (ms) |
|---|---:|---:|---:|---:|---:|---:|
| `hardened` | 80 | 20 | 20 | 1 | 1151.1 | 2113.3 |
| `naive` | 80 | 40 | 0 | 0 | 2330.5 | 3288.0 |

## 5. Exact Reproduction Commands

```bash
# Build sandbox image & install deps
uv sync
docker build -f docker/Dockerfile.sandbox -t verifier-sandbox:latest .

# Unit tests, lint, typecheck
pytest tests/unit -v && ruff check . && mypy src

# Milestone 2: 15-exploit red-team + M2 report
python -m verifier.bench.redteam --backend docker --verifier naive
python -m verifier.bench.redteam --backend docker --verifier hardened
python -m verifier.bench.report_m2

# Milestone 3: 1,000-rollout stress test + Docker vs. Pooled scaling
python -m verifier.bench.stress --rollouts 1000 --concurrency 16
python -m verifier.bench.run --backend docker --concurrency 1,8,16,32,64 --rollouts 100 --timeout-sec 30.0 --run-tag m3_cmp_docker
python -m verifier.bench.run --backend pooled --concurrency 1,8,16,32,64 --rollouts 100 --timeout-sec 30.0 --run-tag m3_cmp_pooled

# Milestone 4: Best-of-N evaluation & final report
python -m verifier.bench.agent_eval --provider local-suite --n 4 --backend pooled
python -m verifier.bench.report_final
```

## 6. Architectural Trade-Offs

| Runtime | Isolation Boundary | Cold-Start / Per-Rollout Overhead | Syscall Attack Surface | Portability | Best Fit |
|---|---|---|---|---|---|
| **Docker per-rollout** | Linux namespaces + cgroups + seccomp | High (`~937 ms` p50 c=1, `>6 s` at c=16) | Shared host/VM kernel (seccomp-filtered) | macOS + Linux | Low-throughput CI or baseline |
| **Pre-warmed Pool (`bwrap` / Docker slots)** | Unprivileged namespaces (`bwrap --unshare-all`) + cgroups v2 / persistent container slots | Low (amortizes container/rootfs creation; `docker exec` on macOS, sub-100ms `bwrap` on Linux) | Shared host/VM kernel | `bwrap` Linux-only; Docker slots macOS + Linux | High-throughput RLVR training loops |
| **gVisor (`runsc`) / Firecracker microVM** | User-space kernel (`runsc`) or dedicated KVM guest kernel | Medium (`~50–150 ms` snapshot restore) | Minimal (intercepted syscalls or KVM) | Linux / KVM | Multi-tenant untrusted execution at scale |
