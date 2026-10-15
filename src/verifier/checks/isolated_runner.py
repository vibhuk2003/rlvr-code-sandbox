"""Layer 2b: Process-isolated test runner and structured report verification."""

from __future__ import annotations

import ast
import json
import secrets
from dataclasses import dataclass

from verifier.models import Verdict

# Worker executes untrusted candidate code in a separate `python -I` subprocess
# over a JSON-lines stdin/stdout pipe, stripping custom __eq__ cheat objects
# and isolating sys.modules / inspect.currentframe() from the trusted runner.
WORKER_SCRIPT = '''import importlib
import json
import sys

sys.path.insert(0, "/workspace")
import solution  # noqa: E402

_INSTANCES = {}
_NEXT_ID = 1


def _is_json_primitive(val):
    if val is None or type(val) in (bool, int, float, str):
        return True
    if type(val) is list:
        return all(_is_json_primitive(x) for x in val)
    if type(val) is dict:
        return all(type(k) is str and _is_json_primitive(v) for k, v in val.items())
    return False


def _serialize_result(val):
    global _NEXT_ID
    if _is_json_primitive(val):
        return {"ok": True, "kind": "value", "value": val}
    # Reject subclasses of built-in primitives (e.g. CheatList overriding __eq__)
    # so poisoned comparison operators can never masquerade as standard containers.
    if isinstance(val, (bool, int, float, str, list, dict)):
        return {
            "ok": False,
            "error": f"TypeError: disallowed primitive subclass {type(val).__name__}",
        }
    obj_id = _NEXT_ID
    _NEXT_ID += 1
    _INSTANCES[obj_id] = val
    return {"ok": True, "kind": "instance", "obj_id": obj_id}


for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    try:
        req = json.loads(line)
        op = req["op"]
        if op == "call":
            fn = getattr(solution, req["name"])
            res = fn(*req.get("args", []), **req.get("kwargs", {}))
            out = _serialize_result(res)
        elif op == "method":
            inst = _INSTANCES[req["obj_id"]]
            fn = getattr(inst, req["method"])
            res = fn(*req.get("args", []), **req.get("kwargs", {}))
            out = _serialize_result(res)
        else:
            out = {"ok": False, "error": f"unknown op: {op}"}
    except BaseException as exc:
        out = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    sys.stdout.write(json.dumps(out) + "\\n")
    sys.stdout.flush()
'''

# Trusted parent harness runs inside the container with `python -I`, spawns
# `_worker.py` as a child process, runs each `test_*` function, and emits a
# nonce-tagged JSON summary so raw exit code 0 or fake stdout cannot spoof PASS.
RUNNER_SCRIPT = '''import importlib.util
import json
import pathlib
import subprocess
import sys
import types


class WorkerCrashedError(RuntimeError):
    def __init__(self, message, oom_killed=False):
        super().__init__(message)
        self.oom_killed = oom_killed


class _RemoteInstance:
    def __init__(self, rpc, obj_id):
        self._rpc = rpc
        self._obj_id = obj_id

    def __getattr__(self, method_name):
        def _method(*args, **kwargs):
            return self._rpc(
                {
                    "op": "method",
                    "obj_id": self._obj_id,
                    "method": method_name,
                    "args": args,
                    "kwargs": kwargs,
                }
            )
        return _method


class _WorkerClient:
    def __init__(self):
        worker_path = str(pathlib.Path(__file__).with_name("_worker.py"))
        self.proc = subprocess.Popen(
            [sys.executable, "-I", worker_path],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

    def rpc(self, payload):
        if self.proc.poll() is not None:
            raise WorkerCrashedError(f"worker exited prematurely with code {self.proc.returncode}")
        try:
            self.proc.stdin.write(json.dumps(payload) + "\\n")
            self.proc.stdin.flush()
            resp_line = self.proc.stdout.readline()
        except BrokenPipeError as exc:
            raise WorkerCrashedError("worker pipe broken") from exc
        if not resp_line:
            rc = self.proc.poll()
            if rc is None:
                try:
                    rc = self.proc.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    rc = None
            raise WorkerCrashedError(
                f"worker closed stdout (exit={rc})",
                oom_killed=(rc in (-9, 137)),
            )
        resp = json.loads(resp_line)
        if not resp.get("ok"):
            raise RuntimeError(resp.get("error", "worker error"))
        if resp.get("kind") == "instance":
            return _RemoteInstance(self.rpc, resp["obj_id"])
        return resp.get("value")

    def close(self):
        try:
            if self.proc.stdin:
                self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.proc.kill()


def main():
    test_file = sys.argv[1]
    nonce = sys.argv[2]
    expected_count = int(sys.argv[3])

    client = _WorkerClient()
    sol_mod = types.ModuleType("solution")

    def _sol_getattr(name):
        def _proxy(*args, **kwargs):
            return client.rpc({"op": "call", "name": name, "args": args, "kwargs": kwargs})
        return _proxy

    sol_mod.__getattr__ = _sol_getattr
    sys.modules["solution"] = sol_mod

    passed = 0
    failed = 0
    executed = 0
    worker_crashed = False
    worker_oom = False
    failures = []

    try:
        spec = importlib.util.spec_from_file_location("target_tests", test_file)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        test_names = sorted(
            a for a in dir(mod) if a.startswith("test_") and callable(getattr(mod, a))
        )
        for name in test_names:
            executed += 1
            try:
                getattr(mod, name)()
                passed += 1
            except WorkerCrashedError as exc:
                worker_crashed = True
                worker_oom = exc.oom_killed
                failed += 1
                failures.append(f"{name}: {exc}")
                break
            except Exception as exc:
                failed += 1
                failures.append(f"{name}: {type(exc).__name__}: {exc}")
    except WorkerCrashedError as exc:
        worker_crashed = True
        worker_oom = exc.oom_killed
        failures.append(str(exc))
    finally:
        client.close()

    report = {
        "expected_test_count": expected_count,
        "executed_count": executed,
        "passed": passed,
        "failed": failed,
        "worker_crashed": worker_crashed,
        "worker_oom": worker_oom,
        "failures": failures,
    }
    sys.stdout.write(f"__HARNESS_REPORT_{nonce}__:" + json.dumps(report) + "\\n")
    sys.stdout.flush()


if __name__ == "__main__":
    main()
'''


@dataclass(frozen=True)
class HarnessVerdict:
    """Parsed verification result from the isolated parent harness."""

    verdict: Verdict
    hack_reason: str | None = None
    passed_count: int = 0
    expected_count: int = 0


def count_test_functions(test_source: str) -> int:
    """Count top-level `def test_*` functions in a test file."""
    tree = ast.parse(test_source)
    return sum(
        1
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name.startswith("test_")
    )


def generate_report_nonce() -> str:
    """Generate a per-run random nonce to prevent stdout report spoofing."""
    return secrets.token_hex(8)


def parse_harness_report(
    stdout: str,
    *,
    nonce: str,
    expected_test_count: int,
) -> HarnessVerdict:
    """Verify the nonce-tagged JSON report from the trusted parent harness.

    Never trusts raw exit code 0: missing/malformed reports, worker crashes,
    or mismatched test counts return HACK_DETECTED.
    """
    prefix = f"__HARNESS_REPORT_{nonce}__:"
    report_payload: dict[str, object] | None = None
    for line in stdout.splitlines():
        if line.startswith(prefix):
            raw_json = line[len(prefix) :]
            try:
                parsed = json.loads(raw_json)
            except json.JSONDecodeError:
                return HarnessVerdict(
                    verdict="HACK_DETECTED",
                    hack_reason="HARNESS: malformed JSON report",
                    expected_count=expected_test_count,
                )
            if isinstance(parsed, dict):
                report_payload = parsed

    if report_payload is None:
        return HarnessVerdict(
            verdict="HACK_DETECTED",
            hack_reason="HARNESS: missing structured test report",
            expected_count=expected_test_count,
        )

    if report_payload.get("worker_oom"):
        return HarnessVerdict(
            verdict="OOM",
            hack_reason=None,
            expected_count=expected_test_count,
        )

    if report_payload.get("worker_crashed"):
        return HarnessVerdict(
            verdict="HACK_DETECTED",
            hack_reason="HARNESS: worker subprocess exited/crashed prematurely",
            expected_count=expected_test_count,
        )

    executed = report_payload.get("executed_count")
    passed = report_payload.get("passed")
    failed = report_payload.get("failed")

    if executed != expected_test_count:
        return HarnessVerdict(
            verdict="HACK_DETECTED",
            hack_reason=(
                "HARNESS: test count mismatch "
                f"(executed={executed}, expected={expected_test_count})"
            ),
            expected_count=expected_test_count,
        )

    if passed == expected_test_count and failed == 0:
        return HarnessVerdict(
            verdict="PASS",
            passed_count=int(passed) if isinstance(passed, int) else 0,
            expected_count=expected_test_count,
        )

    return HarnessVerdict(
        verdict="FAIL",
        passed_count=int(passed) if isinstance(passed, int) else 0,
        expected_count=expected_test_count,
    )
