"""Python AST helpers: extract functions/classes, find enclosing definitions, add line numbers."""
from __future__ import annotations

import ast
from dataclasses import dataclass, field


@dataclass
class Definition:
    """A function, method or class found in a source file."""
    name: str            # e.g. "add" or "Cart.total"
    kind: str            # "function" | "method" | "class"
    start_line: int
    end_line: int
    source: str
    calls: list[str] = field(default_factory=list)   # names of called functions


def _called_names(node: ast.AST) -> list[str]:
    """Collect simple names of functions called inside a node (helps find dependencies)."""
    names: list[str] = []
    for child in ast.walk(node):
        if isinstance(child, ast.Call):
            func = child.func
            if isinstance(func, ast.Name):
                names.append(func.id)
            elif isinstance(func, ast.Attribute):
                names.append(func.attr)
    return sorted(set(names))


def parse_definitions(source: str) -> list[Definition] | None:
    """Return all top-level functions, classes and methods, or None if the file cannot be parsed."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return None
    lines = source.splitlines()
    defs: list[Definition] = []

    def add(node: ast.AST, name: str, kind: str) -> None:
        start = min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])])
        end = getattr(node, "end_lineno", node.lineno)
        defs.append(Definition(name, kind, start, end, "\n".join(lines[start - 1:end]), _called_names(node)))

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            add(node, node.name, "function")
        elif isinstance(node, ast.ClassDef):
            add(node, node.name, "class")
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    add(item, f"{node.name}.{item.name}", "method")
    return defs


def find_enclosing_definition(source: str, line: int) -> Definition | None:
    """Return the smallest function/method that contains `line` (falls back to a class)."""
    defs = parse_definitions(source) or []
    candidates = [d for d in defs if d.start_line <= line <= d.end_line]
    if not candidates:
        return None
    callables = [d for d in candidates if d.kind != "class"] or candidates
    return min(callables, key=lambda d: d.end_line - d.start_line)


def find_definition(source: str, name: str) -> Definition | None:
    for d in parse_definitions(source) or []:
        if d.name == name or d.name.split(".")[-1] == name:
            return d
    return None


def with_line_numbers(source: str) -> str:
    """Prefix each line with its number so the LLM can report accurate line numbers."""
    return "\n".join(f"{i:>4}: {line}" for i, line in enumerate(source.splitlines(), start=1))


def module_name_for(rel_path: str, has_src_dir: bool = False) -> str:
    """Convert 'pkg/mod.py' to 'pkg.mod' (strips a leading 'src/' for src-layout projects)."""
    parts = rel_path.replace("\\", "/").removesuffix(".py").split("/")
    if has_src_dir and parts and parts[0] == "src":
        parts = parts[1:]
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)
