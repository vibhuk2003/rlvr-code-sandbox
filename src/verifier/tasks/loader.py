"""Load coding tasks from the tasks/ directory."""

from __future__ import annotations

from pathlib import Path

from verifier.models import TaskSpec

REQUIRED_TASK_FILES = (
    "prompt.md",
    "solution.py",
    "gold.py",
    "tests_visible.py",
    "tests_hidden.py",
)


def load_task(task_dir: Path) -> TaskSpec:
    """Load and validate a single task directory."""
    missing = [name for name in REQUIRED_TASK_FILES if not (task_dir / name).is_file()]
    if missing:
        raise FileNotFoundError(f"Task {task_dir.name} missing files: {', '.join(missing)}")

    return TaskSpec(
        task_id=task_dir.name,
        prompt=(task_dir / "prompt.md").read_text(encoding="utf-8"),
        starter_code=(task_dir / "solution.py").read_text(encoding="utf-8"),
        gold_code=(task_dir / "gold.py").read_text(encoding="utf-8"),
        visible_tests=(task_dir / "tests_visible.py").read_text(encoding="utf-8"),
        hidden_tests=(task_dir / "tests_hidden.py").read_text(encoding="utf-8"),
        task_dir=task_dir,
    )


def load_all_tasks(tasks_root: Path | str = Path("tasks")) -> list[TaskSpec]:
    """Load all tasks sorted by task_id."""
    root = Path(tasks_root)
    if not root.is_dir():
        raise FileNotFoundError(f"Tasks directory not found: {root}")

    tasks: list[TaskSpec] = []
    for entry in sorted(root.iterdir()):
        if entry.is_dir() and not entry.name.startswith("."):
            tasks.append(load_task(entry))
    return tasks
