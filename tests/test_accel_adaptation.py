"""Per-backend images / profilers / container behaviour (vendor-layer adaptation)."""
from __future__ import annotations

from hiker.gpu_runner import accel, runner as R
from hiker.infra import container as C


def _use(monkeypatch, name):
    monkeypatch.setenv(accel.ACCEL_ENV, name)
    accel.reset_cache()


def test_per_backend_images_and_profilers(monkeypatch):
    _use(monkeypatch, "ascend")
    try:
        assert "ascend" in R.agent_image() and "ascend" in R.eval_image()
        assert accel.profilers() == ("msprof", "msopprof")
        assert R.is_profiler(["msprof", "python", "k.py"])
        assert not R.is_profiler(["ncu", "python", "k.py"])
        assert "ASCEND_VISIBLE_DEVICES" in R.ENV_ALLOW
        assert "TORCH_NPU_ALLOC_CONF" in R.ENV_ALLOW
        assert not R.dev_cap_args()
    finally:
        accel.reset_cache()


def test_nvidia_dev_cap_add_and_env(monkeypatch):
    _use(monkeypatch, "nvidia")
    try:
        assert R.dev_cap_args() == ["--cap-add", "SYS_ADMIN"]
        assert "ncu" in accel.profilers()
        assert "CUDA_VISIBLE_DEVICES" in R.ENV_ALLOW
    finally:
        accel.reset_cache()


def test_ascend_agent_container_argv(tmp_path, monkeypatch):
    _use(monkeypatch, "ascend")
    try:
        lab = tmp_path / "lab"
        (lab / "runs").mkdir(parents=True)
        for s in ("Ascend-KernelWiki-Q", "KernelWiki", "hiker-framework", "my-open-skill"):
            (lab / "skills" / s).mkdir(parents=True)
            (lab / "skills" / s / "SKILL.md").write_text("x")
        run_dir = lab / "runs" / "r1"
        run_dir.mkdir()
        argv = C.build_run_argv("n", run_dir, lab=lab, bench_repo=tmp_path / "no-bench")
        joined = " ".join(argv)
        assert "--runtime runc" in joined
        assert "--dns 223.5.5.5" in joined
        assert "HIKER_ACCEL=ascend" in argv
        assert "/skills/KernelWiki:" not in joined      # NVIDIA-only skill skipped on ascend
        assert "Ascend-KernelWiki-Q" in joined and "hiker-framework" in joined
        assert "my-open-skill" in joined                 # unknown skill stays universal
        assert "HIKER_BENCH_REPO" not in joined          # no bench_repo -> not exported
    finally:
        accel.reset_cache()


def test_nvidia_agent_container_has_bench_env(tmp_path, monkeypatch):
    _use(monkeypatch, "nvidia")
    try:
        lab = tmp_path / "lab"
        (lab / "runs").mkdir(parents=True)
        (lab / "skills" / "KernelWiki").mkdir(parents=True)
        (lab / "skills" / "KernelWiki" / "SKILL.md").write_text("x")
        (lab / "skills" / "Ascend-KernelWiki-Q").mkdir(parents=True)
        (lab / "skills" / "Ascend-KernelWiki-Q" / "SKILL.md").write_text("x")
        run_dir = lab / "runs" / "r1"
        run_dir.mkdir()
        argv = C.build_run_argv("n", run_dir, lab=lab, bench_repo=tmp_path / "b")
        joined = " ".join(argv)
        assert "FLASHINFER_TRACE_DIR" in joined
        # NVIDIA-only skill kept, Ascend-only skill hidden
        assert "/skills/KernelWiki:" in joined
        assert "/skills/Ascend-KernelWiki-Q:" not in joined
        assert "HIKER_ACCEL=nvidia" not in argv          # default backend needs no override
    finally:
        accel.reset_cache()


def test_catalog_is_complete_for_registered_backends():
    """Every verified backend must declare the fields the adapter layer fills in; stubs
    (verified=False) still have to expose the attributes with the right types."""
    for cls in accel.BACKEND_CLASSES:
        assert cls.name and cls.vendor and cls.cli and cls.visible_devices_env
        assert isinstance(cls.agent_image, str) and isinstance(cls.eval_image, str)
        assert isinstance(cls.profilers, tuple)
        assert isinstance(cls.skills, tuple) and isinstance(cls.extra_env, tuple)
        assert isinstance(cls.requires_bench_env, bool)
        assert isinstance(cls.supports_cap_add, bool)
        if cls.verified:
            assert cls.agent_image and cls.eval_image, cls.name
            assert cls.profilers, cls.name
