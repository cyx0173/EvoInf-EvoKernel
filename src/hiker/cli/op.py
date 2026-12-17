"""`hiker op` -- the entry point for user-defined operator tasks (custom ops).

    hiker op init  <dir> [--name N]                 scaffold a minimal, valid op to edit
    hiker op check <dir>                            validate + show how it will be scored
    hiker op add   <dir> [--category C] [--name N]  validate and install into ops/<C>/<N>/
    hiker op list                                   list installed custom ops

An installed op is selected in run.yaml like any benchmark task:
``select: {operators: [Custom/my_op]}`` or ``select: {categories: {Custom: {}}}``.
The file format is documented in docs/custom_ops.md and custom_op.py.
"""

from __future__ import annotations

import argparse
import pathlib
import shutil
import sys
from typing import List

from ..bench.adapters.sol_execbench import custom_op

DEFAULT_CATEGORY = "Custom"


def _print_check(op_dir: pathlib.Path, warnings: List[str]) -> None:
    info = custom_op.summary(op_dir)
    print(f"OK  {op_dir}")
    for k in ("workloads", "baseline", "metric", "evaluator"):
        print(f"  {k:<10} {info[k]}")
    for w in warnings:
        print(f"  warning: {w}")


def cmd_init(a) -> int:
    dest = pathlib.Path(a.dir).resolve()
    name = a.name or dest.name
    try:
        custom_op.scaffold(dest, name)
    except FileExistsError as e:
        print(f"hiker op init: {e}", file=sys.stderr)
        return 2
    print(f"scaffolded custom op {name!r} in {dest}")
    print("  edit definition.json / reference.py / workload.jsonl, optionally add baseline.py,")
    print("  fill timings.csv (baseline_ms / sol_ms) and eval.py; then `hiker op check` it.")
    return 0


def cmd_check(a) -> int:
    op_dir = pathlib.Path(a.dir).resolve()
    try:
        warnings = custom_op.check(op_dir, name=op_dir.name)
    except ValueError as e:
        print(f"hiker op check: {e}", file=sys.stderr)
        return 1
    _print_check(op_dir, warnings)
    return 0


def cmd_add(a) -> int:
    src = pathlib.Path(a.dir).resolve()
    category = a.category
    name = a.name or src.name
    if category in custom_op.RESERVED_CATEGORIES:
        print(f"hiker op add: category {category!r} belongs to SOL-ExecBench; pick another "
              f"(e.g. {DEFAULT_CATEGORY})", file=sys.stderr)
        return 2
    if not custom_op._NAME_RE.match(category):
        print(f"hiker op add: invalid category {category!r}", file=sys.stderr)
        return 2
    try:
        warnings = custom_op.check(src, name=name)
    except ValueError as e:
        print(f"hiker op add: {e}", file=sys.stderr)
        return 1
    dest = custom_op.ops_root() / category / name
    if dest.resolve() == src:
        print(f"{src} is already installed as {category}/{name}")
        return 0
    if dest.exists():
        if not a.force:
            print(f"hiker op add: {dest} exists (use --force to replace it)", file=sys.stderr)
            return 2
        shutil.rmtree(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    files = [f for f in (*custom_op.REQUIRED_FILES, *custom_op.OPTIONAL_FILES)
             if (src / f).is_file()]
    dest.mkdir()
    for f in files:
        shutil.copyfile(src / f, dest / f)
    _print_check(dest, warnings)
    print(f"installed as task {category}/{name}; select it in run.yaml with")
    print(f"  select: {{operators: [{category}/{name}]}}")
    return 0


def cmd_list(a) -> int:
    root = custom_op.ops_root()
    found = False
    for cat in custom_op.categories():
        for name in custom_op.list_ops(cat):
            found = True
            info = custom_op.summary(root / cat / name)
            print(f"{cat}/{name:<32} workloads={info['workloads']:<3} metric={info['metric']:<9} "
                  f"evaluator={info['evaluator']}")
    if not found:
        print(f"no custom ops under {root} (add one with `hiker op add <dir>`)")
    return 0


def add_parser(sub) -> None:
    p = sub.add_parser(
        "op", help="[user] define custom operator tasks (interface, reference, workloads, ...)",
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ops = p.add_subparsers(dest="op_cmd", required=True)

    s = ops.add_parser("init", help="scaffold a minimal, valid custom op to edit")
    s.add_argument("dir")
    s.add_argument("--name", default=None, help="definition name (default: directory name)")
    s.set_defaults(func=cmd_init)

    s = ops.add_parser("check", help="validate a custom op directory and show how it is scored")
    s.add_argument("dir")
    s.set_defaults(func=cmd_check)

    s = ops.add_parser("add", help="validate and install a custom op into ops/<category>/<name>/")
    s.add_argument("dir")
    s.add_argument("--category", default=DEFAULT_CATEGORY,
                   help=f"task category, i.e. the part before '/' (default {DEFAULT_CATEGORY})")
    s.add_argument("--name", default=None, help="task name (default: directory name)")
    s.add_argument("--force", action="store_true", help="replace an installed op of that name")
    s.set_defaults(func=cmd_add)

    s = ops.add_parser("list", help="list installed custom ops")
    s.set_defaults(func=cmd_list)
