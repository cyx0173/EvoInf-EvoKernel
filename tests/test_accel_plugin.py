"""External accelerator plugin loading and skill_sources mounting."""
from __future__ import annotations

from hiker.gpu_runner import accel, runner as R
from hiker.infra import container as C

PLUGIN_SRC = '''\
from hiker.gpu_runner.accel import AccelBackend, CardInfo, CardModel, run_cli


class MiniBackend(AccelBackend):
    name = "mini"
    vendor = "MiniCard"
    cli = "mini-smi"
    visible_devices_env = "MINI_VISIBLE_DEVICES"
    agent_image = "mini-agent:v1"
    eval_image = "mini-eval:v1"
    profilers = ("mini-prof",)
    occupied_mb = 2048
    requires_bench_env = False
    supports_cap_add = False
    skill_sources = ({skill_dir!r},)
    extra_env = ("MINI_HOME",)

    @staticmethod
    def parse_smi(text):
        cards = []
        for line in text.splitlines():
            p = [x.strip() for x in line.split(",")]
            if len(p) == 5:
                i, free, used, total, util = (int(x) for x in p)
                cards.append(CardInfo(i, free, used, total, util, occupied_mb=2048))
        return sorted(cards, key=lambda c: c.index)

    def query(self):
        return self.parse_smi(run_cli([self.cli, "info"]))

    def describe(self):
        cards = self.query()
        if not cards:
            return None
        return CardModel(name=self.vendor, arch="MINI1", count=len(cards))

    def docker_device_args(self, index):
        return ["--device", f"/dev/mini{{index}}"]
'''


def _write_plugin(tmp_path, monkeypatch):
    skill_dir = tmp_path / "mycard-profiling-skill"
    skill_dir.mkdir()
    (skill_dir / "SKILL.md").write_text("x")
    pdir = tmp_path / "accel.d"
    pdir.mkdir()
    (pdir / "mini.py").write_text(PLUGIN_SRC.format(skill_dir=str(skill_dir)))
    monkeypatch.setenv(accel.PLUGIN_ENV, str(pdir))
    accel.load_plugins(refresh=True)
    return pdir, skill_dir


def test_external_plugin_auto_registers_and_detects(tmp_path, monkeypatch):
    pdir, skill_dir = _write_plugin(tmp_path, monkeypatch)
    try:
        assert "mini" in accel.BACKENDS
        monkeypatch.setenv(accel.ACCEL_ENV, "mini")
        accel.reset_cache()
        b = accel.detect()
        assert b.name == "mini"
        assert b.docker_device_args(3) == ["--device", "/dev/mini3"]
        assert b.skill_sources == (str(skill_dir),)
        # env vars declared by the plugin flow into the allowlist
        assert "MINI_VISIBLE_DEVICES" in accel.env_vars()
        assert "MINI_HOME" in accel.env_vars()
        assert "MINI_HOME" in R.env_allow()
        # images / profilers come from the backend
        assert R.agent_image() == "mini-agent:v1" and R.eval_image() == "mini-eval:v1"
        assert R.is_profiler(["mini-prof", "python", "x.py"])
        assert not R.dev_cap_args()
        assert str(pdir) in accel.plugin_dirs()
    finally:
        monkeypatch.delenv(accel.ACCEL_ENV, raising=False)
        accel.unregister_backend("mini")
        accel.reset_cache()


def test_plugin_skill_sources_and_plugin_dir_in_agent_container(tmp_path, monkeypatch):
    pdir, skill_dir = _write_plugin(tmp_path, monkeypatch)
    try:
        monkeypatch.setenv(accel.ACCEL_ENV, "mini")
        accel.reset_cache()
        lab = tmp_path / "lab"
        (lab / "runs").mkdir(parents=True)
        (lab / "skills" / "KernelWiki").mkdir(parents=True)
        (lab / "skills" / "KernelWiki" / "SKILL.md").write_text("x")
        (lab / "skills" / "hiker-framework").mkdir(parents=True)
        (lab / "skills" / "hiker-framework" / "SKILL.md").write_text("x")
        run_dir = lab / "runs" / "r1"
        run_dir.mkdir()
        argv = C.build_run_argv("n", run_dir, lab=lab, bench_repo=tmp_path / "no-bench")
        joined = " ".join(argv)
        assert "HIKER_ACCEL=mini" in argv
        assert any(a.startswith("HIKER_ACCEL_PLUGIN_DIR=") for a in argv)
        assert f"{pdir.resolve()}:{pdir.resolve()}:ro" in argv
        # external skill_sources mounted for every CLI
        for d in C.SKILL_DIRS:
            assert f"{skill_dir.resolve()}:{d}/mycard-profiling-skill:ro" in argv
        # NVIDIA-only repo skill hidden, universal kept
        assert "/skills/KernelWiki:" not in joined
        assert "hiker-framework" in joined
        assert "HIKER_BENCH_REPO" not in joined   # requires_bench_env=False, no bench
    finally:
        monkeypatch.delenv(accel.ACCEL_ENV, raising=False)
        accel.unregister_backend("mini")
        accel.reset_cache()


def test_plugin_dir_mounted_and_env_set_in_exec_container(tmp_path, monkeypatch):
    pdir, _ = _write_plugin(tmp_path, monkeypatch)
    try:
        monkeypatch.setenv(accel.ACCEL_ENV, "mini")
        accel.reset_cache()
        cwd = tmp_path / "work"
        cwd.mkdir()
        args = R.build_docker_cmd(["python3", "-c", "print(1)"], gpu=0, cwd=cwd, env={})
        assert f"{pdir.resolve()}:{pdir.resolve()}:ro" in args
        assert f"HIKER_ACCEL_PLUGIN_DIR={pdir.resolve()}" in args
        assert "HIKER_ACCEL=mini" in args
        assert "MINI_HOME" in R.env_allow()
    finally:
        monkeypatch.delenv(accel.ACCEL_ENV, raising=False)
        accel.unregister_backend("mini")
        accel.reset_cache()
