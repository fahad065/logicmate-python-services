"""The service must start on Python 3.9 (the Mac system Python used for local
runs) as well as 3.11 (production Docker). Tests usually run on a newer
Python, so this scans the source for syntax that only breaks on 3.9:
`X | Y` in annotations (use Optional[...] / Union[...]) and `match`
statements. Every new job in jobs/ is checked automatically."""
import ast
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
FILES = sorted([ROOT / "main.py", *ROOT.joinpath("app").rglob("*.py"), *ROOT.joinpath("jobs").rglob("*.py")])


def _has_pipe(node) -> bool:
    return node is not None and any(isinstance(n, ast.BinOp) and isinstance(n.op, ast.BitOr) for n in ast.walk(node))


def _problems(path: pathlib.Path):
    tree = ast.parse(path.read_text(), filename=str(path))
    if any(isinstance(n, ast.ImportFrom) and n.module == "__future__" and any(a.name == "annotations" for a in n.names)
           for n in tree.body):
        future = True
    else:
        future = False
    for node in ast.walk(tree):
        if type(node).__name__ == "Match":
            yield f"{path.name}:{node.lineno} uses a match statement (Python 3.10+)"
        annotations = []
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            annotations += [a.annotation for a in node.args.args + node.args.kwonlyargs + node.args.posonlyargs]
            annotations += [node.args.vararg and node.args.vararg.annotation, node.args.kwarg and node.args.kwarg.annotation, node.returns]
        elif isinstance(node, ast.AnnAssign):
            annotations.append(node.annotation)
        for ann in annotations:
            # Even with `from __future__ import annotations`, FastAPI/pydantic and
            # dataclasses evaluate some annotations at runtime, so never allow it.
            if _has_pipe(ann):
                yield f"{path.name}:{ann.lineno} uses 'X | Y' in a type hint — write Optional[...] / Union[...]" + (" (even with __future__)" if future else "")


def test_source_runs_on_python_39():
    problems = [p for f in FILES for p in _problems(f)]
    assert not problems, "Python 3.9 incompatible syntax:\n" + "\n".join(problems)
