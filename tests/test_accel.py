"""Accelerator backend detection and parsers (hermetic: no vendor CLI is executed).

Only NVIDIA runs on real hardware; every other backend is pinned here by feeding
recorded/documented CLI output through its parser.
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


# ---- Huawei Ascend (npu-smi info, 910C layout verified on card) ----

NPU_INFO = """\
+------------------------------------------------------------------------------------------------+
| npu-smi 25.5.0                   Version: 25.5.0                                               |
+---------------------------+---------------+----------------------------------------------------+
| NPU   Name                | Health        | Power(W)    Temp(C)           Hugepages-Usage(page)|
| Chip  Phy-ID              | Bus-Id        | AICore(%)   Memory-Usage(MB)  HBM-Usage(MB)        |
+===========================+===============+====================================================+
| 0     Ascend910           | OK            | 168.7       41                0    / 0             |
| 0     0                   | 0000:9D:00.0  | 0           0    / 0          3224 / 65536         |
+------------------------------------------------------------------------------------------------+
| 0     Ascend910           | OK            | -           42                0    / 0             |
| 1     1                   | 0000:9F:00.0  | 0           0    / 0          2893 / 65536         |
+===========================+===============+====================================================+
| 1     Ascend910           | OK            | 169.1       41                0    / 0             |
| 0     2                   | 0000:99:00.0  | 87          0    / 0          3196 / 65536         |
+===========================+===============+====================================================+
+---------------------------+---------------+----------------------------------------------------+
| NPU     Chip              | Process id    | Process name             | Process memory(MB)      |
+===========================+===============+====================================================+
| 0       0                 | 440066        | VLLMWorker_DP            | 59793                   |
+===========================+===============+====================================================+
| No running processes found in NPU 1                                                            |
+===========================+===============+====================================================+
"""


def test_ascend_parse_info():
    cards = A.AscendBackend.parse_info(NPU_INFO)
    # 3 dies, numbered in table order; the process table row attaches to die (npu=0, chip=0)
    assert [(c.index, c.mem_used_mb, c.mem_total_mb, c.util_pct, c.n_procs) for c in cards] == [
        (0, 3224, 65536, 0, 1), (1, 2893, 65536, 0, 0), (2, 3196, 65536, 87, 0)]
    assert cards[0].occupied_mb == 6144
    # die 0 has a process -> occupied; die 1 is an idle ~3 GB die and NOT occupied at 6144
    assert cards[0].occupied and not cards[1].occupied
    m = A.AscendBackend.parse_model(NPU_INFO)
    assert (m.name, m.arch, m.mem_gb, m.count) == ("Ascend Ascend910", "AscendAscend910", 64, 3)
    assert A.AscendBackend.parse_model("") is None


def test_ascend_docker_args_expose_one_npu():
    b = A.AscendBackend()
    args = b.docker_device_args(1)
    assert args[:4] == ["--runtime", "ascend", "--device", "/dev/davinci1"]
    assert "/dev/davinci0" not in args
    # the runtime does not renumber: the visible variable carries the host chip number
    assert b.container_env(1) == {"ASCEND_VISIBLE_DEVICES": "1"}
    assert b.host_env(1) == {"ASCEND_VISIBLE_DEVICES": "1", "ASCEND_RT_VISIBLE_DEVICES": "1"}
    assert b.profilers == ("msprof", "msopprof")
    assert b.verified


# ---- Hygon DCU (hy-smi, rocm-smi compatible CSV) ----

HY_CSV = """\
device,GPU use (%),VRAM Total Memory (B),VRAM Total Used Memory (B)
card0,12,68702699520,1073741824
card1,0,68702699520,0
"""


def test_hygon_parse_csv():
    cards = A.HygonDcuBackend.parse_csv(HY_CSV)
    assert [(c.index, c.util_pct, c.mem_used_mb, c.mem_total_mb) for c in cards] == [
        (0, 12, 1024, 65520), (1, 0, 0, 65520)]
    assert A.HygonDcuBackend.parse_csv("") == []
    assert A.HygonDcuBackend.parse_csv("foo,bar\n1,2\n") == []   # unknown header


def test_hygon_docker_args():
    args = A.HygonDcuBackend().docker_device_args(1)
    assert "/dev/kfd" in args and "HIP_VISIBLE_DEVICES=1" in args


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
    assert not b.verified or cls in (A.NvidiaBackend, A.AscendBackend)


def test_describe_via_run(monkeypatch):
    monkeypatch.setattr(A, "_run", lambda cmd, timeout=30: NPU_INFO)
    assert A.AscendBackend().describe().name == "Ascend Ascend910"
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
