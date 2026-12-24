"""JSON spec -> accelerator plugin .py generator."""
from __future__ import annotations

import importlib.util
import json
import pathlib

import pytest

from hiker.gpu_runner import accel
from hiker.gpu_runner.accel import plugin_gen

TEMPLATE_JSON = pathlib.Path(plugin_gen.__file__).with_name("backends") / "_template.json"


def _spec(tmp_path):
    skill = tmp_path / "mini-skill"
    skill.mkdir()
    (skill / "SKILL.md").write_text("x")
    return {
        "class_name": "MiniSpecBackend",
        "name": "minispec",
        "vendor": "MiniSpec",
        "cli": "minispec-smi",
        "visible_devices_env": "MINISPEC_VISIBLE_DEVICES",
        "extra_visible_env_vars": ["MINISPEC_ALT"],
        "verified": False,
        "agent_image": "minispec-agent:v1",
        "eval_image": "minispec-eval:v1",
        "profilers": ["minispec-prof"],
        "occupied_mb": 2048,
        "skills": ["hiker-framework"],
        "skill_sources": [str(skill)],
        "extra_env": ["MINISPEC_HOME"],
        "query": {"cmd": ["{cli}", "info"], "parser": "csv5"},
        "describe": {"cmd": [], "parser": ""},
        "docker_device_args": ["--device", "/dev/minispec{index}"],
        "container_env": {"MINISPEC_VISIBLE_DEVICES": "{index}"},
        "host_env": {"MINISPEC_VISIBLE_DEVICES": "{index}", "MINISPEC_ALT": "{index}"},
    }


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_template_json_is_valid_and_reports_missing_fields():
    tmpl = json.loads(TEMPLATE_JSON.read_text())
    errors, _warnings = plugin_gen.check_spec(tmpl)
    assert any("class_name" in e for e in errors)
    assert any("name" in e for e in errors)
    assert any("query" in e or "query_python" in e for e in errors)


def test_generate_plugin_from_json_and_run(tmp_path, monkeypatch):
    spec = _spec(tmp_path)
    spec_path = tmp_path / "minispec.json"
    spec_path.write_text(json.dumps(spec))
    errors, warnings = plugin_gen.check_spec_file(spec_path)
    assert errors == []
    assert not any("profilers" in w for w in warnings)

    out = plugin_gen.generate_file(spec_path)  # default: same dir, .py
    assert out == tmp_path / "minispec.py"
    mod = _load(out, "generated_minispec")
    fake = "0, 60000, 4000, 64000, 7\n1, 50000, 14000, 64000, 0\n"
    monkeypatch.setattr(mod, "run_cli", lambda cmd, timeout=30: fake)
    b = mod.MiniSpecBackend()
    cards = b.query()
    assert [(c.index, c.mem_free_mb, c.occupied_mb) for c in cards] == [
        (0, 60000, 2048), (1, 50000, 2048)]
    m = b.describe()
    assert (m.name, m.arch, m.mem_gb, m.count) == ("MiniSpec", "MINISPEC", 62, 2) or (
        m.name, m.count) == ("MiniSpec", 2)
    assert b.docker_device_args(3) == ["--device", "/dev/minispec3"]
    assert b.container_env(3) == {"MINISPEC_VISIBLE_DEVICES": "3"}
    assert b.host_env(2) == {"MINISPEC_VISIBLE_DEVICES": "2", "MINISPEC_ALT": "2"}
    assert b.skill_sources == tuple(spec["skill_sources"])
    assert b.extra_env == ("MINISPEC_HOME",)
    assert b.extra_visible_env_vars == ("MINISPEC_ALT",)


def test_generated_file_drops_into_plugin_dir(tmp_path, monkeypatch):
    spec = _spec(tmp_path)
    pdir = tmp_path / "accel.d"
    spec_path = tmp_path / "minispec.json"
    spec_path.write_text(json.dumps(spec))
    plugin_gen.generate_file(spec_path, pdir / "minispec.py")
    monkeypatch.setenv(accel.PLUGIN_ENV, str(pdir))
    accel.load_plugins(refresh=True)
    try:
        assert "minispec" in accel.BACKENDS
        monkeypatch.setenv(accel.ACCEL_ENV, "minispec")
        accel.reset_cache()
        assert accel.detect().name == "minispec"
    finally:
        monkeypatch.delenv(accel.ACCEL_ENV, raising=False)
        accel.unregister_backend("minispec")
        accel.reset_cache()


def test_generate_rejects_missing_fields_and_bad_parser(tmp_path):
    bad = {"class_name": "X", "name": "x"}
    with pytest.raises(ValueError, match=r"missing/empty"):
        plugin_gen.generate(bad)
    spec = _spec(tmp_path)
    spec["query"]["parser"] = "no-such-parser"
    with pytest.raises(ValueError, match=r"query.parser"):
        plugin_gen.generate(spec)
