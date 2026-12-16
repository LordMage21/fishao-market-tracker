"""Repository-wide checks for the typing rules in ``AGENTS.md``.

The Python gate covers every first-party module, including tests and the
maintenance scripts.  ``mypy`` intentionally checks only the production code:
PySide6 test doubles produce too many framework false positives.  The QML gate
allows ``property var`` only where a value genuinely crosses the Qt boundary as
a ``QVariantMap``, a JavaScript object or a polymorphic ``QObject``.
"""

from __future__ import annotations

import ast
import re
import unittest
from pathlib import Path

ROOT: Path = Path(__file__).resolve().parent.parent
PACKAGE: Path = ROOT / "fishao_market"
TESTS: Path = ROOT / "tests"
SCRIPTS: Path = ROOT / "scripts"
QML: Path = PACKAGE / "ui" / "qml"
QT_BOUNDARY: str = "Qt boundary:"


def _python_files() -> list[Path]:
    files = [ROOT / "main.py", *PACKAGE.rglob("*.py"), *TESTS.glob("*.py"), *SCRIPTS.glob("*.py")]
    return sorted(path for path in files if path.is_file())


def _qml_files() -> list[Path]:
    return sorted(QML.glob("*.qml"))


def _function_annotations(node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[str]:
    """Return human-readable names of annotation holes in one function."""
    missing: list[str] = []
    arguments = [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]
    for argument in arguments:
        if argument.arg not in ("self", "cls") and argument.annotation is None:
            missing.append(f"argument {argument.arg!r}")
    if node.args.vararg is not None and node.args.vararg.annotation is None:
        missing.append(f"argument *{node.args.vararg.arg}")
    if node.args.kwarg is not None and node.args.kwarg.annotation is None:
        missing.append(f"argument **{node.args.kwarg.arg}")
    if node.returns is None:
        missing.append("return type")
    return missing


def _has_future_annotations(tree: ast.Module) -> bool:
    return any(
        isinstance(node, ast.ImportFrom)
        and node.module == "__future__"
        and any(alias.name == "annotations" for alias in node.names)
        for node in tree.body
    )


def _annotation_contains_explicit_any(annotation: ast.AST) -> bool:
    return any(
        isinstance(node, ast.Name) and node.id == "Any"
        or isinstance(node, ast.Attribute) and node.attr == "Any"
        for node in ast.walk(annotation)
    )


class TypingTests(unittest.TestCase):
    """Keep the project-wide typing contract enforceable without Qt stubs."""

    def test_python_modules_have_docstring_and_future_annotations(self) -> None:
        failures: list[str] = []
        for path in _python_files():
            source = path.read_text(encoding="utf-8-sig")
            tree = ast.parse(source)
            if ast.get_docstring(tree) is None:
                failures.append(f"{path.relative_to(ROOT)}: missing module docstring")
            if not _has_future_annotations(tree):
                failures.append(f"{path.relative_to(ROOT)}: missing future annotations import")
        self.assertEqual([], failures)

    def test_python_functions_are_fully_annotated(self) -> None:
        failures: list[str] = []
        for path in _python_files():
            tree = ast.parse(path.read_text(encoding="utf-8-sig"))
            for node in ast.walk(tree):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                missing = _function_annotations(node)
                if missing:
                    failures.append(
                        f"{path.relative_to(ROOT)}:{node.lineno} {node.name}: "
                        + ", ".join(missing)
                    )
        self.assertEqual([], failures)

    def test_python_module_and_class_variables_are_annotated(self) -> None:
        failures: list[str] = []
        for path in _python_files():
            tree = ast.parse(path.read_text(encoding="utf-8-sig"))
            for node in tree.body:
                if isinstance(node, ast.Assign):
                    if isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Name):
                        # Functional TypedDict syntax is a type declaration, not
                        # a mutable module variable.  The keyword form is needed
                        # for the reserved ``global`` key in EstimateConfig.
                        if node.value.func.id == "TypedDict":
                            continue
                    failures.append(
                        f"{path.relative_to(ROOT)}:{node.lineno}: module variable needs an annotation"
                    )
                if not isinstance(node, ast.ClassDef):
                    continue
                for child in node.body:
                    if not isinstance(child, ast.Assign):
                        continue
                    if child.targets and any(
                        isinstance(target, ast.Name) and target.id == "_fields_"
                        for target in child.targets
                    ):
                        continue
                    if isinstance(child.value, ast.Call) and isinstance(child.value.func, ast.Name):
                        # Qt properties and signals are declared by the framework;
                        # their runtime descriptors are not plain Python values.
                        if child.value.func.id in ("Property", "Signal"):
                            continue
                    failures.append(
                        f"{path.relative_to(ROOT)}:{child.lineno}: class variable needs an annotation"
                    )
        self.assertEqual([], failures)

    def test_python_annotations_do_not_use_explicit_any(self) -> None:
        failures: list[str] = []
        for path in _python_files():
            tree = ast.parse(path.read_text(encoding="utf-8-sig"))
            for node in ast.walk(tree):
                annotations: list[ast.AST] = []
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    arguments = [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]
                    annotations.extend(
                        argument.annotation for argument in arguments if argument.annotation is not None
                    )
                    if node.args.vararg is not None and node.args.vararg.annotation is not None:
                        annotations.append(node.args.vararg.annotation)
                    if node.args.kwarg is not None and node.args.kwarg.annotation is not None:
                        annotations.append(node.args.kwarg.annotation)
                    if node.returns is not None:
                        annotations.append(node.returns)
                elif isinstance(node, ast.AnnAssign):
                    annotations.append(node.annotation)
                for annotation in annotations:
                    if _annotation_contains_explicit_any(annotation):
                        failures.append(
                            f"{path.relative_to(ROOT)}:{getattr(node, 'lineno', 0)}: explicit Any"
                        )
        self.assertEqual([], failures)

    def test_qml_var_properties_document_the_qt_boundary(self) -> None:
        failures: list[str] = []
        for path in _qml_files():
            lines = path.read_text(encoding="utf-8-sig").splitlines()
            for index, line in enumerate(lines):
                if not re.search(r"\bproperty\s+var\b", line):
                    continue
                context = line
                if index:
                    context += "\n" + lines[index - 1]
                if QT_BOUNDARY not in context:
                    failures.append(
                        f"{path.relative_to(ROOT)}:{index + 1}: property var needs a "
                        f"'{QT_BOUNDARY}' comment"
                    )
        self.assertEqual([], failures)


if __name__ == "__main__":
    unittest.main()
