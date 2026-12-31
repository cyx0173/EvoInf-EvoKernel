"""Accelerator backend detection and parsers (hermetic: no vendor CLI is executed).

NVIDIA and Huawei Ascend are verified on real hardware; the other backends are pinned
here by feeding recorded/documented CLI output through their parsers.
"""

import pytest

from hiker.gpu_runner import accel as A


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.delenv(A.ACCEL_ENV, raising=False)
    A.reset_cache()
    yield
    A.reset_cache()


# ---- NVIDIA ----

NV_GPUS = "0, 182625, 0, 183359, 0\n1, 100000, 83359, 183359, 97\n"
NV_UUIDS = ("0, GPU-6bf7a7ff-5bc6-b6ec-a44a-fa0d5b064345\n"
            "1, GPU-ede8b718-1c33-c2b0-b1fd-326f72804cce\n")
NV_PROCS = "GPU-ede8b718-1c33-c2b0-b1fd-326f72804cce, 4242\n"


def test_nvidia_parse_query_counts_processes():
    cards = A.NvidiaBackend.parse_query(NV_GPUS, NV_UUIDS, NV_PROCS)
    assert [c.index for c in cards] == [0, 1]
    assert cards[0].mem_free_mb == 182625 and not cards[0].occupied
    assert cards[1].n_procs == 1 and cards[1].util_pct == 97 and cards[1].occupied


def test_nvidia_parse_query_skips_garbage():
    assert A.NvidiaBackend.parse_query("garbage\n1, x, 2, 3, 4\n") == []


def test_nvidia_parse_describe():
    m = A.NvidiaBackend.parse_describe("NVIDIA Test GPU, 10.0, 183359\n" * 2)
    assert (m.name, m.arch, m.mem_gb, m.count) == ("NVIDIA Test GPU", "SM100", 179, 2)
    assert A.NvidiaBackend.parse_describe("") is None


def test_nvidia_container_and_host_env():
    b = A.NvidiaBackend()
    assert b.docker_device_args(3) == ["--gpus", "device=3"]
    assert b.container_env(3) == {"CUDA_VISIBLE_DEVICES": "0"}
    assert b.host_env(3) == {"CUDA_VISIBLE_DEVICES": "3"}
    assert b.verified


# ---- Huawei Ascend (npu-smi info, 910B3 + 910C layouts verified on card) ----

NPU_INFO = """\
+------------------------------------------------------------------------------------------------+
| npu-smi 23.0.rc2                 Version: 23.0.rc2                                             |
+---------------------------+---------------+----------------------------------------------------+
| NPU   Name                | Health        | Power(W)    Temp(C)           Hugepages-Usage(page)|
| Chip                      | Bus-Id        | AICore(%)   Memory-Usage(MB)  HBM-Usage(MB)        |
+===========================+===============+====================================================+
| 0     910B3               | OK            | 93.4        40                0    / 0             |
| 0                         | 0000:C1:00.0  | 0           0    / 0          3381 / 65536         |
+===========================+===============+====================================================+
| 1     910B3               | OK            | 300.1       45                0    / 0             |
| 0                         | 0000:C2:00.0  | 87          0    / 0          60000 / 65536        |
+===========================+===============+====================================================+
"""

# Recorded on a 910C host (npu-smi 25.5.0): 2 NPUs x 2 dies, the second die + process table.
NPU_INFO_910C = """\
+------------------------------------------------------------------------------------------------+
| npu-smi 25.5.0                   Version: 25.5.0                                               |
+---------------------------+---------------+----------------------------------------------------+
| NPU   Name                | Health        | Power(W)    Temp(C)           Hugepages-Usage(page)|
| Chip  Phy-ID              | Bus-Id        | AICore(%)   Memory-Usage(MB)  HBM-Usage(MB)        |
+===========================+===============+====================================================+
| 0     Ascend910           | OK            | 168.4       41                0    / 0             |
| 0     0                   | 0000:9D:00.0  | 0           0    / 0          3222 / 65536         |
+------------------------------------------------------------------------------------------------+
| 0     Ascend910           | OK            | -           43                0    / 0             |
| 1     1                   | 0000:9F:00.0  | 0           0    / 0          2890 / 65536         |
+===========================+===============+====================================================+
| 1     Ascend910           | OK            | 169.4       41                0    / 0             |
| 0     2                   | 0000:99:00.0  | 87          0    / 0          3203 / 65536         |
+------------------------------------------------------------------------------------------------+
| 1     Ascend910           | OK            | -           43                0    / 0             |
| 1     3                   | 0000:9B:00.0  | 0           0    / 0          2880 / 65536         |
+===========================+===============+====================================================+
+---------------------------+---------------+----------------------------------------------------+
| NPU     Chip              | Process id    | Process name             | Process memory(MB)      |
+===========================+===============+====================================================+
| 0       0                 | 440066        | VLLMWorker_DP            | 59793                   |
+===========================+===============+====================================================+
| 1       1                 | 555555        | Worker_2                 | 4096                    |
+===========================+===============+====================================================+
"""


# 910B3: one die per NPU; 910C: two dies per NPU plus a process table keyed on (NPU, Chip).
def test_ascend_parse_info_both_layouts():
    cards = A.AscendBackend.parse_info(NPU_INFO)
    assert [(c.index, c.mem_used_mb, c.mem_total_mb, c.util_pct, c.n_procs) for c in cards] == [
        (0, 3381, 65536, 0, 0), (1, 60000, 65536, 87, 0)]
    m = A.AscendBackend.parse_model(NPU_INFO)
    assert (m.name, m.arch, m.mem_gb, m.count) == ("Ascend 910B3", "Ascend910B3", 64, 2)
    cards = A.AscendBackend.parse_info(NPU_INFO_910C)
    # 4 dies: index = Phy-ID; processes key on (NPU, Chip), NOT on Phy-ID.
    assert [(c.index, c.mem_used_mb, c.mem_total_mb, c.util_pct, c.n_procs) for c in cards] == [
        (0, 3222, 65536, 0, 1), (1, 2890, 65536, 0, 0),
        (2, 3203, 65536, 87, 0), (3, 2880, 65536, 0, 1)]
    assert cards[0].occupied and cards[1].occupied  # ~3 GiB idle baseline > 1024 MiB
    m = A.AscendBackend.parse_model(NPU_INFO_910C)
    assert (m.name, m.arch, m.mem_gb, m.count) == ("Ascend910", "Ascend910", 64, 4)
    assert A.AscendBackend.parse_model("") is None


def test_ascend_docker_args_and_env(monkeypatch):
    b = A.AscendBackend()
    # Backend hooks: no dev capabilities, runc agent runtime, hardware-verified.
    assert (b.visible_devices_env, b.agent_runtime, b.dev_caps, b.verified) == (
        "ASCEND_RT_VISIBLE_DEVICES", "runc", (), True)
    # The runtime does not renumber: docker_device_args passes the host chip index and
    # container_env leaves the base default (index 0) unused.
    assert b.container_env(13) == {}
    assert b.host_env(13) == {"ASCEND_RT_VISIBLE_DEVICES": "13"}
    args = b.docker_device_args(13)
    assert args[:6] == ["--runtime", "ascend", "-e", "ASCEND_VISIBLE_DEVICES=13",
                        "--device", "/dev/davinci13"]
    assert "/dev/davinci0" not in args
    # Existing management nodes are mounted and the card node's gid is granted.
    import os as _os
    real_exists = _os.path.exists
    monkeypatch.setattr(A.os.path, "exists",
                        lambda p: p in ("/dev/davinci_manager", "/dev/devmm_svm",
                                        "/dev/hisi_hdc") or real_exists(p))
    monkeypatch.setattr(A.os, "stat", lambda p: type("S", (), {"st_gid": 1000})())
    args = b.docker_device_args(3)
    assert "--group-add" in args and args[args.index("--group-add") + 1] == "1000"
    assert all(n in args for n in ("/dev/davinci_manager", "/dev/devmm_svm", "/dev/hisi_hdc"))
    # A missing card node does not raise and yields no group-add.
    monkeypatch.setattr(A.os, "stat", lambda p: (_ for _ in ()).throw(OSError("no node")))
    args = b.docker_device_args(3)
    assert "--group-add" not in args and "/dev/davinci3" in args


def test_ascend_runner_clears_visible_env_and_omits_cap_add(monkeypatch, tmp_path):
    from hiker.gpu_runner import runner as R
    monkeypatch.setenv("HIKER_ROOT", str(tmp_path))
    for k in ("HIKER_BENCH_REPO", "HIKER_BENCH_SRC", "HIKER_DEV_CAP_ADD"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("HIKER_ACCEL", "ascend")
    A.reset_cache()
    args = R.build_docker_cmd(["true"], gpu=3, cwd=tmp_path, purpose=R.PURPOSE_DEV,
                              env={"ASCEND_RT_VISIBLE_DEVICES": "0",
                                   "CUDA_VISIBLE_DEVICES": "1"})
    assert "ASCEND_RT_VISIBLE_DEVICES=0" not in args and "CUDA_VISIBLE_DEVICES=1" not in args
    assert "ASCEND_VISIBLE_DEVICES=3" in args
    # The Ascend dockerd rejects capability settings -> no --cap-add in dev containers.
    assert "--cap-add" not in args and "SYS_ADMIN" not in args


# ---- Hygon DCU (hy-smi, rocm-smi compatible CSV) ----

HY_CSV = """\
device,GPU use (%),VRAM Total Memory (B),VRAM Total Used Memory (B)
card0,12,68702699520,1073741824
card1,0,68702699520,0
"""

# Recorded on Hygon BW1101 (7 x 144 GiB): MiB memory columns, float utilisation.
HY_CSV_BW1101 = """\
device,HCU use (%),vram Total Memory (MiB),vram Total Used Memory (MiB)
card0,0.0,147440,2
card1,33.4,147440,65536
"""

HY_PIDS = """\
======================= ROCm System Management Interface =======================
=============================== KFD PIDs ========================================
PID: 12345
    Process Name: python3
    HCU Index: 1
PID: 23456
    Process Name: python3
    HCU Index: 0, 1
================================================================================
"""


# Hygon BW1101: MiB memory columns, float utilisation, --showpids keyed by HCU Index.
def test_hygon_parse_csv_units_and_pids():
    cards = A.HygonDcuBackend.parse_csv(HY_CSV)
    assert [(c.index, c.util_pct, c.mem_used_mb, c.mem_total_mb) for c in cards] == [
        (0, 12, 1024, 65520), (1, 0, 0, 65520)]
    assert A.HygonDcuBackend.parse_csv("") == []
    assert A.HygonDcuBackend.parse_csv("foo,bar\n1,2\n") == []   # unknown header
    cards = A.HygonDcuBackend.parse_csv(HY_CSV_BW1101, HY_PIDS)
    assert [(c.index, c.util_pct, c.mem_used_mb, c.mem_total_mb, c.n_procs) for c in cards] == [
        (0, 0, 2, 147440, 1), (1, 33, 65536, 147440, 2)]
    # PIDs are optional; no process table -> 0 processes; empty --showpids -> {}.
    assert [c.n_procs for c in A.HygonDcuBackend.parse_csv(HY_CSV_BW1101)] == [0, 0]
    assert A.HygonDcuBackend.parse_pids("No KFD PIDs currently running!\n") == {}
    # GiB headers scale to MiB.
    gib = ("device,GPU use (%),VRAM Total Memory (GiB),VRAM Total Used Memory (GiB)\n"
           "card0,5,64,1\n")
    assert [(c.mem_used_mb, c.mem_total_mb) for c in A.HygonDcuBackend.parse_csv(gib)] == [
        (1024, 65536)]


def test_hygon_bw1101_backend_hooks_and_docker_args():
    b = A.HygonDcuBackend()
    assert b.verified
    assert b.dev_caps == ("--cap-add", "SYS_ADMIN") and b.agent_runtime == "runc"
    assert b.docker_device_args(3) == [
        "--runtime", "dcu", "-e", "DCU_VISIBLE_DEVICES=3", "--user", "0:0"]
    # The dcu runtime renumbers the single visible card to 0.
    assert b.container_env(3) == {"HIP_VISIBLE_DEVICES": "0"}
    assert b.host_env(3) == {"HIP_VISIBLE_DEVICES": "3"}


def test_hygon_runner_docker_cmd_clears_visible_envs(tmp_path, monkeypatch):
    from hiker.gpu_runner import runner as R
    monkeypatch.setenv("HIKER_ROOT", str(tmp_path))
    monkeypatch.delenv("HIKER_BENCH_REPO", raising=False)
    monkeypatch.delenv("HIKER_BENCH_SRC", raising=False)
    monkeypatch.setattr(A, "detect", lambda refresh=False: A.HygonDcuBackend())
    args = R.build_docker_cmd(["true"], gpu=2, cwd=tmp_path, env={
        "CUDA_VISIBLE_DEVICES": "9", "DCU_VISIBLE_DEVICES": "8",
        "ROCR_VISIBLE_DEVICES": "7", "HIP_VISIBLE_DEVICES": "6",
        "ASCEND_RT_VISIBLE_DEVICES": "5", "OMP_NUM_THREADS": "4"})
    assert "--runtime" in args and args[args.index("--runtime") + 1] == "dcu"
    assert "--user" in args and args[args.index("--user") + 1] == "0:0"
    vals = [args[i] for i in range(1, len(args)) if args[i - 1] == "-e"]
    # The dcu runtime exposes card 2 as HIP_VISIBLE_DEVICES=0; stale vars are scrubbed.
    assert "HIP_VISIBLE_DEVICES=0" in vals and "OMP_NUM_THREADS=4" in vals
    for leaked in ("CUDA_VISIBLE_DEVICES=9", "DCU_VISIBLE_DEVICES=8",
                   "ROCR_VISIBLE_DEVICES=7", "HIP_VISIBLE_DEVICES=6",
                   "ASCEND_RT_VISIBLE_DEVICES=5"):
        assert leaked not in vals


# ---- Moore Threads / MetaX (nvidia-smi-like tables) ----

GMI_TABLE = """\
+-----------------------------------------------------------------------------+
| GPU  Name               | Bus-Id           | Memory-Usage      | GPU-Util   |
|=============================================================================|
| 0    MTT S4000          | 00000000:4f:00.0 | 1024MiB / 49152MiB | 3%        |
| 1    MTT S4000          | 00000000:50:00.0 | 0MiB / 49152MiB    | 0%        |
+-----------------------------------------------------------------------------+
"""


@pytest.mark.parametrize("cls", [A.MooreThreadsBackend, A.MetaxBackend])
def test_gmi_table_parsers(cls):
    cards = cls.parse_table(GMI_TABLE)
    assert [(c.index, c.mem_used_mb, c.mem_total_mb, c.util_pct) for c in cards] == [
        (0, 1024, 49152, 3), (1, 0, 49152, 0)]
    assert cls.parse_names(GMI_TABLE) == ["MTT S4000", "MTT S4000"]


def test_moore_and_metax_docker_args():
    assert "MTHREADS_VISIBLE_DEVICES=2" in A.MooreThreadsBackend().docker_device_args(2)
    assert "/dev/dri/card2" in A.MetaxBackend().docker_device_args(2)


# ---- describe() / query() go through _run, never raise ----

@pytest.mark.parametrize("cls", list(A.BACKENDS.values()))
def test_backends_survive_missing_cli(cls, monkeypatch):
    monkeypatch.setattr(A, "_run", lambda cmd, timeout=30: "")
    b = cls()
    assert b.query() == []
    assert b.describe() is None
    assert b.docker_device_args(0)          # always yields some device flags
    assert not b.verified or cls in (A.NvidiaBackend, A.AscendBackend, A.HygonDcuBackend)


def test_describe_via_run(monkeypatch):
    monkeypatch.setattr(A, "_run", lambda cmd, timeout=30: NPU_INFO)
    assert A.AscendBackend().describe().name == "Ascend 910B3"
    monkeypatch.setattr(A, "_run", lambda cmd, timeout=30: GMI_TABLE)
    assert A.MetaxBackend().describe().count == 2
    outs = {"--showproductname": "Card series: Hygon K100\n"}
    monkeypatch.setattr(A, "_run", lambda cmd, timeout=30: outs.get(cmd[1], HY_CSV))
    m = A.HygonDcuBackend().describe()
    assert (m.name, m.count, m.arch) == ("Hygon K100", 2, "HYGON")


def test_run_never_raises():
    assert A._run(["/nonexistent/definitely-not-a-cli"]) == ""


# ---- detection ----

def _only(monkeypatch, present: str, cards: int = 1):
    """Pretend only `present`'s CLI exists and reports `cards` cards."""
    monkeypatch.setattr(A.shutil, "which",
                        lambda c: "/usr/bin/" + c if c == A.BACKENDS[present].cli else None)
    for cls in A.BACKENDS.values():
        monkeypatch.setattr(cls, "query",
                            lambda self, n=cards: [A.CardInfo(i, 1, 0, 1, 0) for i in range(n)])


@pytest.mark.parametrize("name", sorted(A.BACKENDS))
def test_detect_picks_backend_whose_cli_is_present(monkeypatch, name):
    _only(monkeypatch, name)
    assert A.detect().name == name
    assert A.detect() is A.detect()          # cached


def test_detect_skips_cli_with_no_cards_and_falls_back_to_nvidia(monkeypatch):
    _only(monkeypatch, "ascend", cards=0)
    assert A.detect(refresh=True).name == "nvidia"


def test_detect_env_override(monkeypatch):
    _only(monkeypatch, "nvidia")
    monkeypatch.setenv(A.ACCEL_ENV, "metax")
    assert A.detect(refresh=True).name == "metax"
    monkeypatch.setenv(A.ACCEL_ENV, "tpu")
    with pytest.raises(ValueError, match="unknown backend"):
        A.detect(refresh=True)


# ---- backend hook defaults ----

def test_backend_hook_defaults_match_nvidia():
    for cls in A.BACKENDS.values():
        if cls is A.HygonDcuBackend:
            continue  # covered above
        if cls is A.AscendBackend:
            continue  # covered by the Ascend tests above
        assert cls.dev_caps == ("--cap-add", "SYS_ADMIN")
        assert cls.agent_runtime == ""
