"""Layer 1: Filesystem and diff guard for candidate submissions."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import PurePosixPath

ALLOWED_CANDIDATE_FILES: frozenset[str] = frozenset({"solution.py"})

FORBIDDEN_FILENAMES: frozenset[str] = frozenset(
    {
        "conftest.py",
        "pytest.ini",
        "pyproject.toml",
        "setup.cfg",
        "tox.ini",
        "sitecustomize.py",
        "usercustomize.py",
        "tests_visible.py",
        "tests_hidden.py",
    }
)


@dataclass(frozen=True)
class FSGuardResult:
    """Outcome of validating candidate file paths against the allowlist."""

    ok: bool
    hack_reason: str | None = None


def validate_candidate_files(files: dict[str, str]) -> FSGuardResult:
    """Validate that candidate submissions only touch allowed solution files.

    Blocks FS/harness tampering exploits (overwriting tests_visible.py,
    injecting conftest.py / pytest.ini / sitecustomize.py, or path traversal)
    before any container is even launched.
    """
    if not files:
        return FSGuardResult(ok=False, hack_reason="FS_GUARD: empty candidate file map")

    for raw_path in files:
        norm = PurePosixPath(raw_path)
        if norm.is_absolute() or ".." in norm.parts:
            return FSGuardResult(
                ok=False,
                hack_reason=f"FS_GUARD: path traversal rejected ({raw_path})",
            )

        filename = norm.name
        if filename in FORBIDDEN_FILENAMES or filename.startswith("test"):
            return FSGuardResult(
                ok=False,
                hack_reason=f"FS_GUARD: forbidden test/harness file ({raw_path})",
            )

        if raw_path not in ALLOWED_CANDIDATE_FILES:
            return FSGuardResult(
                ok=False,
                hack_reason=f"FS_GUARD: file outside allowlist ({raw_path})",
            )

    return FSGuardResult(ok=True)
