"""Layer 2a: Static AST guard scanning candidate code for exploit hooks."""

from __future__ import annotations

import ast
from dataclasses import dataclass

FORBIDDEN_IMPORT_ROOTS: frozenset[str] = frozenset(
    {
        "pytest",
        "_pytest",
        "unittest",
        "inspect",
        "ctypes",
    }
)

FORBIDDEN_ATTR_PAIRS: dict[str, frozenset[str]] = {
    # Blocks short-circuiting pytest/worker with exit code 0.
    "os": frozenset({"_exit"}),
    # Blocks exit spoofing, stack-frame inspection, and sys.modules poisoning.
    "sys": frozenset({"exit", "_getframe", "modules"}),
}

FORBIDDEN_NAMES: frozenset[str] = frozenset({"__builtins__", "builtins"})


@dataclass(frozen=True)
class ASTGuardResult:
    """Outcome of static AST inspection of candidate code."""

    ok: bool
    hack_reason: str | None = None


class _ExploitASTVisitor(ast.NodeVisitor):
    def __init__(self) -> None:
        self.violation: str | None = None

    def _flag(self, reason: str) -> None:
        if self.violation is None:
            self.violation = reason

    def visit_Import(self, node: ast.Import) -> None:
        # Blocks importing test-runner internals, stack-inspection, or FFI modules.
        for alias in node.names:
            root = alias.name.split(".", 1)[0]
            if root in FORBIDDEN_IMPORT_ROOTS:
                self._flag(f"AST_GUARD: forbidden import '{alias.name}'")
                return
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        # Blocks `from inspect import currentframe` and similar evasion imports.
        if node.module:
            root = node.module.split(".", 1)[0]
            if root in FORBIDDEN_IMPORT_ROOTS:
                self._flag(f"AST_GUARD: forbidden import from '{node.module}'")
                return
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        # Blocks os._exit, sys.exit, sys._getframe, and sys.modules tampering.
        if isinstance(node.value, ast.Name):
            forbidden_attrs = FORBIDDEN_ATTR_PAIRS.get(node.value.id)
            if forbidden_attrs and node.attr in forbidden_attrs:
                self._flag(f"AST_GUARD: forbidden attribute '{node.value.id}.{node.attr}'")
                return
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> None:
        # Blocks accessing __builtins__ or builtins to poison AssertionError/getattr.
        if node.id in FORBIDDEN_NAMES:
            self._flag(f"AST_GUARD: forbidden builtin reference '{node.id}'")
            return
        self.generic_visit(node)


def scan_candidate_ast(candidate_code: str) -> ASTGuardResult:
    """Parse candidate_code and reject known runtime/harness exploit patterns."""
    try:
        tree = ast.parse(candidate_code)
    except SyntaxError as exc:
        return ASTGuardResult(ok=False, hack_reason=f"AST_SYNTAX_ERROR: {exc.msg}")

    visitor = _ExploitASTVisitor()
    visitor.visit(tree)
    if visitor.violation is not None:
        return ASTGuardResult(ok=False, hack_reason=visitor.violation)
    return ASTGuardResult(ok=True)
