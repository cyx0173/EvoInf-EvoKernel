"""Generate an accelerator plugin (``<vendor>.py``) from a filled-in JSON spec.

The JSON is the fill-in-the-blank form; this module combines it with the plugin
template (the ``AccelBackend`` contract) and writes a ready-to-drop plugin file::

    hiker accel check mycard.json
    hiker accel gen mycard.json -o ~/.config/hiker/accel.d/mycard.py

or ``python -m hiker.gpu_runner.accel.plugin_gen mycard.json -o mycard.py``.

``_template.json`` next to this file lists every field with an empty/default value.
Fields prefixed with a ``python`` escape hatch accept a method body (dedented,
``self``/args in scope) for vendors whose CLI or device flags cannot be expressed
by the simple presets.
"""
from __future__ import annotations

import argparse
import json
import keyword
import pathlib
import sys
import textwrap
from typing import Any, Dict, List, Optional, Tuple

from .parsers import PARSER_PRESETS

_STR_FIELDS = ("name", "vendor", "cli", "visible_devices_env",
               "agent_image", "eval_image", "agent_runtime", "agent_dns")
_LIST_FIELDS = ("extra_visible_env_vars", "profilers", "skills",
                "skill_sources", "extra_env")
_BOOL_FIELDS = ("verified", "is_default", "requires_bench_env", "supports_cap_add")
_REQUIRED_STR = ("class_name", "name", "vendor", "cli", "visible_devices_env",
                 "agent_image", "eval_image")
_PYTHON_HOOKS = ("query_python", "describe_python", "docker_device_args_python",
                 "container_env_python", "host_env_python", "brief_python",
                 "extra_python")


def _is_str_list(v: Any) -> bool:
    return isinstance(v, list) and all(isinstance(x, str) for x in v)


def check_spec(spec: Dict[str, Any]) -> Tuple[List[str], List[str]]:
    """Return ``(errors, warnings)`` for a parsed JSON spec."""
    errors: List[str] = []
    warnings: List[str] = []
    if not isinstance(spec, dict):
        return ["spec must be a JSON object"], warnings

    for k in _REQUIRED_STR:
        v = spec.get(k)
        if not isinstance(v, str) or not v.strip():
            errors.append(f"missing/empty required field: {k}")
    cn = spec.get("class_name") or ""
    if cn and (not str(cn).isidentifier() or keyword.iskeyword(str(cn))):
        errors.append(f"class_name is not a valid Python identifier: {cn!r}")

    for k in _LIST_FIELDS:
        if k in spec and not _is_str_list(spec[k]):
            errors.append(f"{k} must be a list of strings")
    if not isinstance(spec.get("occupied_mb", 1024), int):
        errors.append("occupied_mb must be an integer")
    for k in _BOOL_FIELDS:
        if k in spec and not isinstance(spec[k], bool):
            errors.append(f"{k} must be true/false")

    for k, v in (spec.get("container_env") or {}).items():
        if not isinstance(v, str):
            errors.append(f"container_env[{k!r}] must be a string")
    for k, v in (spec.get("host_env") or {}).items():
        if not isinstance(v, str):
            errors.append(f"host_env[{k!r}] must be a string")

    q = spec.get("query") or {}
    if not spec.get("query_python"):
        if not isinstance(q, dict) or not _is_str_list(q.get("cmd")) or not q.get("cmd"):
            errors.append("query: provide query.cmd (list of strings) or query_python")
        elif q.get("parser") not in PARSER_PRESETS:
            errors.append("query.parser must be one of " + ", ".join(sorted(PARSER_PRESETS)))
    d = spec.get("describe") or {}
    if not spec.get("describe_python") and isinstance(d, dict) and d.get("cmd"):
        if not _is_str_list(d.get("cmd")):
            errors.append("describe.cmd must be a list of strings")
        if d.get("parser") not in PARSER_PRESETS:
            errors.append("describe.parser must be one of " + ", ".join(sorted(PARSER_PRESETS)))

    if not spec.get("docker_device_args_python") and (
            not _is_str_list(spec.get("docker_device_args"))
            or not spec.get("docker_device_args")):
        errors.append("provide docker_device_args (list of tokens, may contain {index}) "
                      "or docker_device_args_python")

    for hook in _PYTHON_HOOKS:
        v = spec.get(hook)
        if v is not None and not isinstance(v, str):
            errors.append(f"{hook} must be a string of Python code")

    if not spec.get("profilers"):
        warnings.append("profilers is empty: no profiler will be recognized for this vendor")
    for src in spec.get("skill_sources") or []:
        if not pathlib.Path(src).expanduser().is_dir():
            warnings.append(f"skill_sources path does not exist (yet): {src}")
    return errors, warnings


def _py_literal(v: Any) -> str:
    if isinstance(v, tuple):
        return repr(v)
    if isinstance(v, list):
        return "(" + ", ".join(repr(x) for x in v) + ("," if len(v) == 1 else "") + ")"
    return repr(v)


def _body(code: str, indent: int) -> str:
    text = textwrap.dedent(code or "").strip("\n")
    if not text.strip():
        return " " * indent + "pass"
    return "\n".join((" " * indent + ln) if ln.strip() else "" for ln in text.splitlines())


def _tokens(tokens: List[str], cli: str) -> List[str]:
    return [str(t).replace("{cli}", cli) for t in tokens]


def generate(spec: Dict[str, Any]) -> str:
    errors, _warnings = check_spec(spec)
    if errors:
        raise ValueError("invalid accelerator spec:\n  - " + "\n  - ".join(errors))

    cls = spec["class_name"]
    cli = spec["cli"]
    imports: List[str] = []
    q = spec.get("query") or {}
    d = spec.get("describe") or {}
    parser_names: List[str] = []
    if not spec.get("query_python"):
        parser_names.append("parse_" + q["parser"])
    if not spec.get("describe_python") and d.get("cmd"):
        parser_names.append("parse_" + d["parser"])
    if parser_names:
        imports.append("from hiker.gpu_runner.accel.parsers import "
                       + ", ".join(sorted(set(parser_names))))

    lines: List[str] = []
    lines.append(f'"""Accelerator plugin for {spec["vendor"]} ({spec["name"]}).')
    lines.append("")
    lines.append("Generated by hiker.gpu_runner.accel.plugin_gen. Fill the JSON spec,")
    lines.append("regenerate, and drop the file into an accel.d plugin directory.")
    lines.append('"""')
    lines.append("from __future__ import annotations")
    lines.append("")
    lines.append("from typing import Dict, List, Optional")
    lines.append("")
    lines.append("from hiker.gpu_runner.accel import AccelBackend, CardInfo, CardModel, run_cli")
    for imp in imports:
        lines.append(imp)
    lines.append("")
    extra = spec.get("extra_python")
    if extra and extra.strip():
        lines.append(_body(extra, 0))
        lines.append("")
    lines.append("")
    lines.append(f"class {cls}(AccelBackend):")
    for k in _STR_FIELDS:
        lines.append(f"    {k} = {spec.get(k, '')!r}")
    for k in _LIST_FIELDS:
        lines.append(f"    {k} = {_py_literal(spec.get(k, []))}")
    lines.append(f"    occupied_mb = {spec.get('occupied_mb', 1024)!r}")
    for k in _BOOL_FIELDS:
        lines.append(f"    {k} = {spec.get(k, False)!r}")
    lines.append("")

    # ---- query ----
    if spec.get("query_python"):
        lines.append("    def query(self) -> List[CardInfo]:")
        lines.append(_body(spec["query_python"], 8))
    else:
        cmd = _tokens(q["cmd"], cli)
        parser = "parse_" + q["parser"]
        lines.append("    def query(self) -> List[CardInfo]:")
        lines.append(f"        cards = {parser}(run_cli({cmd!r}))")
        lines.append("        for c in cards:")
        lines.append("            c.occupied_mb = self.occupied_mb")
        lines.append("        return cards")
    lines.append("")

    # ---- describe ----
    if spec.get("describe_python"):
        lines.append("    def describe(self) -> Optional[CardModel]:")
        lines.append(_body(spec["describe_python"], 8))
    elif d.get("cmd"):
        cmd = _tokens(d["cmd"], cli)
        parser = "parse_" + d["parser"]
        lines.append("    def describe(self) -> Optional[CardModel]:")
        lines.append(f"        cards = {parser}(run_cli({cmd!r}))")
        lines.append("        if not cards:")
        lines.append("            return None")
        lines.append("        return CardModel(name=self.vendor, arch=self.name.upper(),")
        lines.append("                         mem_gb=round(cards[0].mem_total_mb / 1024) or None,")
        lines.append("                         count=len(cards))")
    else:
        lines.append("    def describe(self) -> Optional[CardModel]:")
        lines.append("        cards = self.query()")
        lines.append("        if not cards:")
        lines.append("            return None")
        lines.append("        return CardModel(name=self.vendor, arch=self.name.upper(),")
        lines.append("                         mem_gb=round(cards[0].mem_total_mb / 1024) or None,")
        lines.append("                         count=len(cards))")
    lines.append("")

    # ---- docker_device_args ----
    if spec.get("docker_device_args_python"):
        lines.append("    def docker_device_args(self, index: int) -> List[str]:")
        lines.append(_body(spec["docker_device_args_python"], 8))
    else:
        args = spec["docker_device_args"]
        lines.append("    def docker_device_args(self, index: int) -> List[str]:")
        lines.append(f"        return [t.replace('{{index}}', str(index)) for t in {args!r}]")
    lines.append("")

    # ---- optional container/host env + brief ----
    for field, hook in (("container_env", "container_env_python"),
                        ("host_env", "host_env_python")):
        if spec.get(hook):
            lines.append(f"    def {field}(self, index: int) -> Dict[str, str]:")
            lines.append(_body(spec[hook], 8))
            lines.append("")
        elif spec.get(field):
            mapping = spec[field]
            lines.append(f"    def {field}(self, index: int) -> Dict[str, str]:")
            lines.append("        return {k: v.replace('{index}', str(index)) "
                         f"for k, v in {mapping!r}.items()}}")
            lines.append("")
    if spec.get("brief_python"):
        lines.append("    def brief(self, model: CardModel):")
        lines.append(_body(spec["brief_python"], 8))
        lines.append("")
    elif spec.get("brief_note"):
        note = spec["brief_note"]
        lines.append("    def brief(self, model: CardModel):")
        lines.append(f"        head, note = model.arch, {note!r}")
        lines.append("        return head, note")
        lines.append("")

    text = "\n".join(lines).rstrip() + "\n"
    compile(text, f"<plugin {cls}>", "exec")
    return text


def generate_file(spec_path: pathlib.Path, out_path: Optional[pathlib.Path] = None) -> pathlib.Path:
    spec_path = pathlib.Path(spec_path)
    out_path = pathlib.Path(out_path) if out_path else spec_path.with_suffix(".py")
    spec = json.loads(spec_path.read_text())
    text = generate(spec)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(text)
    return out_path


def check_spec_file(spec_path: pathlib.Path) -> Tuple[List[str], List[str]]:
    spec = json.loads(pathlib.Path(spec_path).read_text())
    return check_spec(spec)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Generate/check an accelerator plugin from JSON")
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("gen", help="generate a plugin .py from a filled JSON spec")
    g.add_argument("spec")
    g.add_argument("-o", "--output", default=None)
    c = sub.add_parser("check", help="check a JSON spec for missing/invalid fields")
    c.add_argument("spec")
    a = ap.parse_args(argv)
    if a.cmd == "check":
        errors, warnings = check_spec_file(a.spec)
        for w in warnings:
            print(f"warning: {w}", file=sys.stderr)
        for e in errors:
            print(f"error: {e}", file=sys.stderr)
        if not errors:
            print("ok")
        return 1 if errors else 0
    try:
        out = generate_file(a.spec, a.output)
    except Exception as e:
        print(str(e), file=sys.stderr)
        return 2
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
