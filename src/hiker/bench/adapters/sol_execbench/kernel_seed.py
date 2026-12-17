"""Seed kernel generation (DESIGN §10.1).

Decision 8: don't depend on the repo's solutions/ tree; always derive from the task's own
reference.py -- it contains both get_inputs() and run(), so stripping get_inputs() yields a
correct but slow starting point.
"""

from __future__ import annotations

import ast
import json
import pathlib
from typing import Dict

SOLUTION_TEMPLATE: Dict[str, object] = {
    "name": "",
    "definition": "",
    "author": "hiker",
    "spec": {
        "languages": ["pytorch"],
        "target_hardware": ["LOCAL"],
        "entry_point": "kernel.py::run",
        "destination_passing_style": False,
        "dependencies": ["torch"],
    },
    "sources": [{"path": "kernel.py", "content": ""}],
}

_DROP = {"get_inputs"}


def derive_kernel(reference_py: pathlib.Path) -> str:
    src = pathlib.Path(reference_py).read_text()
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return src  # if it can't be parsed, copy it verbatim -- better than not running at all
    keep = [
        n
        for n in tree.body
        if not (isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in _DROP)
        and not (isinstance(n, ast.If) and ast.dump(n.test).find("__main__") != -1)
    ]
    tree.body = keep
    out = ast.unparse(tree) if hasattr(ast, "unparse") else src
    header = ("# Starting point: derived from the task's reference.py (get_inputs stripped). "
              "Correct but slow; optimize run().\n")
    return header + out + "\n"


def write_seed(problem_dir: pathlib.Path, submit_dir: pathlib.Path, op_name: str) -> None:
    problem_dir, submit_dir = pathlib.Path(problem_dir), pathlib.Path(submit_dir)
    submit_dir.mkdir(parents=True, exist_ok=True)
    (submit_dir / "kernel.py").write_text(derive_kernel(problem_dir / "reference.py"))

    definition = json.loads((problem_dir / "definition.json").read_text())
    sol = json.loads(json.dumps(SOLUTION_TEMPLATE))
    sol["name"] = f"{op_name}_agent"
    sol["definition"] = definition["name"]
    (submit_dir / "solution.json").write_text(json.dumps(sol, indent=2) + "\n")
