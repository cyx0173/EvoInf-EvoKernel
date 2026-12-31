"""Accelerator backends: detect which kind of compute card this host has.

hiker's scheduler (``policy`` / ``client.lease`` / ``runner``) only needs four things
from a card vendor:

1. **query**   -- list the cards with index, memory and utilization;
2. **describe** -- a model name / architecture string for the task brief (SPEC.md);
3. **docker**  -- the ``docker create`` flags that expose exactly one card;
4. **visible-devices env** -- the variable that pins a host process to one card
   (used by the ``direct`` backend).

Each vendor implements :class:`AccelBackend`. Only :class:`NvidiaBackend` is
exercised on real hardware; the others are written against the vendors' documented
CLIs (``npu-smi``, ``hy-smi``, ``mthreads-gmi``, ``mx-smi``) and are covered by
static tests that feed recorded output through the parsers. Treat them as adapter
stubs: verify the parsers and docker flags on a real machine before relying on them.

Selection order: ``HIKER_ACCEL=<name>`` if set (fail loudly on an unknown name),
otherwise the first backend whose management CLI is on ``PATH`` and reports at
least one card, otherwise NVIDIA (so behavior on a misconfigured host is unchanged:
an empty card list, which makes every lease wait and time out visibly).
"""

from __future__ import annotations

import abc
import dataclasses
import os
import re
import shutil
import subprocess
from typing import Dict, List, Optional, Sequence, Type

#: Environment variable that forces a backend (``nvidia`` / ``ascend`` / ...).
ACCEL_ENV = "HIKER_ACCEL"


@dataclasses.dataclass
class CardInfo:
    """One compute card as the scheduler sees it."""

    index: int
    mem_free_mb: int
    mem_used_mb: int
    mem_total_mb: int
    util_pct: int
    n_procs: int = 0

    @property
    def occupied(self) -> bool:
        return self.n_procs > 0 or self.mem_used_mb > 1024


@dataclasses.dataclass
class CardModel:
    """What the task brief tells the agent about the hardware."""

    name: str              # Model name reported by the driver
    arch: str              # e.g. "SM100", "Ascend910B"
    mem_gb: Optional[int] = None
    count: int = 0


def _run(cmd: Sequence[str], timeout: int = 30) -> str:
    """Run a vendor CLI and return stdout; any failure returns "" (never raises)."""
    try:
        return subprocess.run(list(cmd), capture_output=True, text=True,
                              timeout=timeout).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def _num(s: str) -> Optional[int]:
    m = re.search(r"-?\d+(?:\.\d+)?", s or "")
    return int(float(m.group())) if m else None


class AccelBackend(abc.ABC):
    """Vendor adapter. Subclasses override the class attributes and the parsers."""

    #: Short name used by ``HIKER_ACCEL`` and in logs.
    name: str = ""
    #: Human-readable vendor name.
    vendor: str = ""
    #: Management CLI whose presence on PATH signals this vendor.
    cli: str = ""
    #: Env var that limits a host process to one card (``direct`` backend).
    visible_devices_env: str = ""
    #: Verified on real hardware? Only NVIDIA is; the rest are static-tested stubs.
    verified: bool = False
    #: Extra ``docker create`` flags for the ``dev`` purpose.
    dev_caps: tuple = ("--cap-add", "SYS_ADMIN")
    #: Docker runtime for the agent container; empty means the image default.
    agent_runtime: str = ""

    def available(self) -> bool:
        return bool(self.cli) and shutil.which(self.cli) is not None

    # ---- querying ----
    @abc.abstractmethod
    def query(self) -> List[CardInfo]:
        """All cards on this host, sorted by index. Empty list if the CLI fails."""

    @abc.abstractmethod
    def describe(self) -> Optional[CardModel]:
        """Model of card 0 plus the card count, or None if the CLI fails."""

    # ---- containers ----
    @abc.abstractmethod
    def docker_device_args(self, index: int) -> List[str]:
        """``docker create`` flags that expose exactly card ``index`` to the container."""

    def container_env(self, index: int) -> Dict[str, str]:
        """Env vars for the container. Inside it only one card is visible, so its
        index is always 0. Runtimes that do not renumber the visible card to 0 can
        override this in a subclass."""
        return {self.visible_devices_env: "0"} if self.visible_devices_env else {}

    def host_env(self, index: int) -> Dict[str, str]:
        """Env vars that pin a host process (``direct`` backend) to card ``index``."""
        return {self.visible_devices_env: str(index)} if self.visible_devices_env else {}


# --------------------------------------------------------------------------------------
# NVIDIA (verified on real hardware)
# --------------------------------------------------------------------------------------

class NvidiaBackend(AccelBackend):
    name = "nvidia"
    vendor = "NVIDIA"
    cli = "nvidia-smi"
    visible_devices_env = "CUDA_VISIBLE_DEVICES"
    verified = True

    @staticmethod
    def parse_query(gpus_csv: str, uuids_csv: str = "", procs_csv: str = "") -> List[CardInfo]:
        """Parse ``nvidia-smi --query-gpu`` / ``--query-compute-apps`` CSV output.

        Note: ``--query-compute-apps`` can come back empty under container / PID
        namespace isolation, so memory usage is the main occupancy signal.
        """
        cards: Dict[int, CardInfo] = {}
        for line in gpus_csv.strip().splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) != 5:
                continue
            try:
                i, free, used, total, util = (int(float(p)) for p in parts)
            except ValueError:
                continue
            cards[i] = CardInfo(i, free, used, total, util)
        uuid_to_idx: Dict[str, int] = {}
        for line in uuids_csv.strip().splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) == 2:
                try:
                    uuid_to_idx[parts[1]] = int(parts[0])
                except ValueError:
                    continue
        for line in procs_csv.strip().splitlines():
            parts = [p.strip() for p in line.split(",")]
            idx = uuid_to_idx.get(parts[0]) if parts else None
            if idx in cards:
                cards[idx].n_procs += 1
        return [cards[i] for i in sorted(cards)]

    def query(self) -> List[CardInfo]:
        return self.parse_query(
            _run([self.cli,
                  "--query-gpu=index,memory.free,memory.used,memory.total,utilization.gpu",
                  "--format=csv,noheader,nounits"]),
            _run([self.cli, "--query-gpu=index,uuid", "--format=csv,noheader"]),
            _run([self.cli, "--query-compute-apps=gpu_uuid,pid", "--format=csv,noheader"]),
        )

    @staticmethod
    def parse_describe(csv: str) -> Optional[CardModel]:
        """Parse ``nvidia-smi --query-gpu=name,compute_cap,memory.total`` output."""
        rows = [[p.strip() for p in line.split(",")]
                for line in csv.strip().splitlines() if line.strip()]
        rows = [r for r in rows if len(r) >= 3]
        if not rows:
            return None
        name, cap, mem = rows[0][:3]
        arch = "SM" + cap.replace(".", "") if cap else "unknown"
        mem_mb = _num(mem)
        return CardModel(name=name, arch=arch,
                         mem_gb=round(mem_mb / 1024) if mem_mb else None, count=len(rows))

    def describe(self) -> Optional[CardModel]:
        return self.parse_describe(_run(
            [self.cli, "--query-gpu=name,compute_cap,memory.total",
             "--format=csv,noheader,nounits"]))

    def docker_device_args(self, index: int) -> List[str]:
        return ["--gpus", f"device={index}"]


# --------------------------------------------------------------------------------------
# Huawei Ascend (verified on real hardware)
# --------------------------------------------------------------------------------------

class AscendBackend(AccelBackend):
    """Huawei Ascend NPU (``npu-smi``; Ascend docker runtime).

    Verified on 910C (8 NPU x 2 dies = 16 logical devices, ``npu-smi 25.5.0``) and keeps
    the 910B3 layout (one die per NPU). Device indices are logical, numbered in table
    order 0..N-1 (not per physical card). ``npu-smi info`` prints two lines per die::

        | 0     910B3    | OK  | 93.4  40  0 / 0 |
        | 0              | 0000:C1:00.0 | 0   0 / 0   3381 / 65536 |
        | 0     Ascend910 | OK  | 168.4 41  0 / 0 |
        | 0     0        | 0000:9D:00.0 | 0   0 / 0  3222 / 65536 |

    The body line carries two ``used / total`` groups (DDR then HBM); the last is the
    device memory. A second table lists processes, one line per process; the text is
    split at its ``Process id`` header because a process row looks like a die row.
    """

    name = "ascend"
    vendor = "Huawei Ascend"
    cli = "npu-smi"
    visible_devices_env = "ASCEND_RT_VISIBLE_DEVICES"
    verified = True
    dev_caps = ()                # the platform dockerd rejects capability settings
    agent_runtime = "runc"       # the host dockerd's default runtime is ascend

    _BUS = re.compile(r"^[0-9A-Fa-f:.]+$")
    _MEM_PAIR = re.compile(r"(\d+)\s*/\s*(\d+)")
    _PROC_HEAD = re.compile(r"\|\s*Process id\s*\|")
    _PROC_ROW = re.compile(r"^\|\s*(\d+)\s+(\d+)\s*\|\s*(\d+)\s*\|")

    @classmethod
    def _parse_rows(cls, text: str) -> List[dict]:
        """Per-die records: index (table order), npu, chip, name, util_pct, used, total,
        n_procs."""
        lines = text.splitlines()
        # The process table is split off at its "Process id" header: those rows look like
        # die body rows.
        cut = next((i for i, ln in enumerate(lines) if cls._PROC_HEAD.search(ln)),
                   len(lines))
        rows: List[dict] = []
        npu, name = None, ""
        for line in lines[:cut]:
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cells) < 3:
                continue
            ids = cells[0].split()
            if not ids or not ids[0].isdigit():
                continue
            # Bus-Id + numeric ids in column 0 mark a die body row; else a head row.
            if cls._BUS.match(cells[1]) and ":" in cells[1] and len(ids) <= 2 \
                    and all(x.isdigit() for x in ids):
                # 910C body: <chip> <phy-id> (phy-id is the logical index); 910B3: <chip> only.
                if npu is None:
                    continue
                pairs = cls._MEM_PAIR.findall(cells[2])
                if not pairs:
                    continue
                used, total = (int(x) for x in pairs[-1])
                chip = int(ids[0])
                index = int(ids[1]) if len(ids) > 1 else npu
                rows.append({"index": index, "npu": npu, "chip": chip,
                             "name": name, "util_pct": _num(cells[2].split()[0]) or 0,
                             "used": used, "total": total, "n_procs": 0})
            elif len(ids) >= 2:
                # Head row: <npu> <name> | <health> | <power> ...
                npu, name = int(ids[0]), ids[1]
        # Process rows key on (NPU, Chip), not on the logical /dev/davinci index.
        by_key = {(r["npu"], r["chip"]): r for r in rows}
        for line in lines[cut:]:
            m = cls._PROC_ROW.match(line)
            if m:
                r = by_key.get((int(m.group(1)), int(m.group(2))))
                if r is not None:
                    r["n_procs"] += 1
        return sorted(rows, key=lambda r: r["index"])

    @classmethod
    def parse_info(cls, text: str) -> List[CardInfo]:
        return [CardInfo(r["index"], max(r["total"] - r["used"], 0), r["used"],
                         r["total"], r["util_pct"], r["n_procs"])
                for r in cls._parse_rows(text)]

    @classmethod
    def parse_model(cls, text: str) -> Optional[CardModel]:
        rows = cls._parse_rows(text)
        if not rows:
            return None
        name = rows[0]["name"]
        return CardModel(name=name if name.startswith("Ascend") else f"Ascend {name}",
                         arch=name if name.startswith("Ascend") else f"Ascend{name}",
                         mem_gb=round(rows[0]["total"] / 1024), count=len(rows))

    def query(self) -> List[CardInfo]:
        return self.parse_info(_run([self.cli, "info"]))

    def describe(self) -> Optional[CardModel]:
        return self.parse_model(_run([self.cli, "info"]))

    def docker_device_args(self, index: int) -> List[str]:
        node = f"/dev/davinci{index}"
        flags = ["--runtime", "ascend", "-e", f"ASCEND_VISIBLE_DEVICES={index}",
                 "--device", node]
        # Mount the management nodes only when present on this host.
        for n in ("/dev/davinci_manager", "/dev/devmm_svm", "/dev/hisi_hdc"):
            if os.path.exists(n):
                flags += ["--device", n]
        # Grant access to the card node's group when it exists.
        try:
            gid = os.stat(node).st_gid
        except OSError:
            gid = None
        if gid is not None:
            flags += ["--group-add", str(gid)]
        return flags

    def container_env(self, index: int) -> Dict[str, str]:
        # ASCEND_VISIBLE_DEVICES is passed by docker_device_args; the Ascend runtime does
        # not renumber the visible die to 0, so the base default does not apply.
        return {}


# --------------------------------------------------------------------------------------
# Static-tested adapter stubs. Parsers follow the vendors' documented table output;
# verify on real hardware before production use.
# --------------------------------------------------------------------------------------

class _RocmLikeBackend(AccelBackend):
    """Shared parser for vendors whose SMI mimics ``rocm-smi`` CSV output
    (Hygon DCU ``hy-smi``)."""

    visible_devices_env = "HIP_VISIBLE_DEVICES"

    @staticmethod
    def parse_csv(text: str, pids: Optional[Dict[int, int]] = None) -> List[CardInfo]:
        """Parse ``--showmeminfo vram --showuse --csv``-style output::

            device,GPU use (%),VRAM Total Memory (B),VRAM Total Used Memory (B)
            device,HCU use (%),vram Total Memory (MiB),vram Total Used Memory (MiB)

        (the second is Hygon BW1101, which reports MiB and a float utilisation).
        Memory columns follow their header unit: MiB/MB as-is, GiB/GB x1024,
        otherwise bytes / 1<<20. ``pids`` maps card index to process count."""
        lines = [ln.strip() for ln in text.strip().splitlines() if ln.strip()]
        if not lines:
            return []
        header = [h.strip().lower() for h in lines[0].split(",")]

        def col(*keys: str) -> Optional[int]:
            for i, h in enumerate(header):
                if all(k in h for k in keys):
                    return i
            return None

        i_dev, i_use = col("device"), col("use")
        i_tot, i_used = col("total", "memory"), col("used")
        if None in (i_dev, i_use, i_tot, i_used):
            return []
        # Convert the memory columns to MiB using the header's unit.
        mem_header = header[i_tot]
        if "(mib)" in mem_header or "(mb)" in mem_header:
            mul, div = 1, 1
        elif "(gib)" in mem_header or "(gb)" in mem_header:
            mul, div = 1024, 1
        else:
            mul, div = 1, 1 << 20
        pids = pids or {}
        cards = []
        for ln in lines[1:]:
            p = [x.strip() for x in ln.split(",")]
            try:
                idx = _num(p[i_dev])
                total = int(float(p[i_tot])) * mul // div
                used = int(float(p[i_used])) * mul // div
                util = _num(p[i_use]) or 0
            except (IndexError, ValueError, TypeError):
                continue
            if idx is None:
                continue
            cards.append(CardInfo(idx, total - used, used, total, util, pids.get(idx, 0)))
        return sorted(cards, key=lambda c: c.index)

    def query(self) -> List[CardInfo]:
        return self.parse_csv(_run([self.cli, "--showmeminfo", "vram", "--showuse", "--csv"]))

    def describe(self) -> Optional[CardModel]:
        cards = self.query()
        if not cards:
            return None
        name = _run([self.cli, "--showproductname"]).strip().splitlines()
        model = next((ln.split(":")[-1].strip() for ln in name if "series" in ln.lower()),
                     self.vendor)
        return CardModel(name=model, arch=self.name.upper(),
                         mem_gb=round(cards[0].mem_total_mb / 1024), count=len(cards))

    def docker_device_args(self, index: int) -> List[str]:
        # ROCm-style: expose the KFD + DRI nodes and restrict with HIP_VISIBLE_DEVICES.
        # Per-card isolation would need the card's renderD node; that mapping is not
        # verified, so isolation here relies on the env var.
        return ["--device", "/dev/kfd", "--device", "/dev/dri",
                "--group-add", "video", "-e", f"HIP_VISIBLE_DEVICES={index}"]


class HygonDcuBackend(_RocmLikeBackend):
    """Hygon DCU (``hy-smi``, ROCm/DTK compatible).

    Verified on BW1101 (7 x 144 GiB, DTK 26.10): the CSV reports MiB and a float
    utilisation, ``--showpids`` keys processes by ``HCU Index``, and the docker
    ``dcu`` runtime passes the selected card through and renumbers it to 0."""

    name = "hygon"
    vendor = "Hygon DCU"
    cli = "hy-smi"
    verified = True
    agent_runtime = "runc"

    @staticmethod
    def parse_pids(pids_text: str) -> Dict[int, int]:
        """Process count per card from ``hy-smi --showpids`` blocks: ``PID: <num>``
        followed by ``HCU Index: <indices>`` (``No KFD PIDs currently running!`` -> {})."""
        counts: Dict[int, int] = {}
        in_pid = False
        for line in pids_text.splitlines():
            if "PID:" in line:
                in_pid = True
                continue
            # Each process block ends with one "HCU Index: ..." line listing its cards.
            if in_pid and "HCU Index:" in line:
                m = re.search(r"HCU Index:\s*([0-9,\s]+)", line)
                for idx in re.findall(r"\d+", m.group(1) if m else ""):
                    counts[int(idx)] = counts.get(int(idx), 0) + 1
                in_pid = False
        return counts

    @classmethod
    def parse_csv(cls, text: str, pids_text: str = "") -> List[CardInfo]:
        return super().parse_csv(text, cls.parse_pids(pids_text) if pids_text else None)

    def query(self) -> List[CardInfo]:
        return self.parse_csv(
            _run([self.cli, "--showmeminfo", "vram", "--showuse", "--csv"]),
            _run([self.cli, "--showpids"]),
        )

    def docker_device_args(self, index: int) -> List[str]:
        # The dcu runtime maps DCU_VISIBLE_DEVICES' card and renumbers it to 0; root is
        # needed for KFD init in a non-root image.
        return ["--runtime", "dcu", "-e", f"DCU_VISIBLE_DEVICES={index}",
                "--user", "0:0"]


class _GmiTableBackend(AccelBackend):
    """Shared parser for nvidia-smi-like table output (Moore Threads ``mthreads-gmi``,
    MetaX ``mx-smi``). Each card row carries ``<used>MiB / <total>MiB`` and ``<util>%``."""

    _ROW = re.compile(r"^\|\s*(\d+)\s+(.+?)\s*\|.*?(\d+)\s*MiB\s*/\s*(\d+)\s*MiB.*?(\d+)\s*%")

    @classmethod
    def parse_table(cls, text: str) -> List[CardInfo]:
        cards = []
        for line in text.splitlines():
            m = cls._ROW.match(line)
            if m:
                idx, _, used, total, util = m.groups()
                cards.append(CardInfo(int(idx), int(total) - int(used), int(used),
                                      int(total), int(util)))
        return sorted(cards, key=lambda c: c.index)

    @classmethod
    def parse_names(cls, text: str) -> List[str]:
        return [m.group(2).strip() for m in map(cls._ROW.match, text.splitlines()) if m]

    def query(self) -> List[CardInfo]:
        return self.parse_table(_run([self.cli]))

    def describe(self) -> Optional[CardModel]:
        out = _run([self.cli])
        cards, names = self.parse_table(out), self.parse_names(out)
        if not cards:
            return None
        return CardModel(name=names[0] if names else self.vendor, arch=self.name.upper(),
                         mem_gb=round(cards[0].mem_total_mb / 1024), count=len(cards))


class MooreThreadsBackend(_GmiTableBackend):
    """Moore Threads MUSA GPU (``mthreads-gmi``; mt-container-toolkit runtime)."""

    name = "moore"
    vendor = "Moore Threads"
    cli = "mthreads-gmi"
    visible_devices_env = "MUSA_VISIBLE_DEVICES"

    def docker_device_args(self, index: int) -> List[str]:
        return ["--runtime", "mthreads", "-e", f"MTHREADS_VISIBLE_DEVICES={index}"]


class MetaxBackend(_GmiTableBackend):
    """MetaX GPU (``mx-smi``; MACA software stack)."""

    name = "metax"
    vendor = "MetaX"
    cli = "mx-smi"
    visible_devices_env = "CUDA_VISIBLE_DEVICES"   # MACA keeps the CUDA-compatible name

    def docker_device_args(self, index: int) -> List[str]:
        return ["--device", "/dev/mxcd", "--device", f"/dev/dri/card{index}",
                "--group-add", "video"]


#: Registration order is the auto-detection order.
BACKENDS: Dict[str, Type[AccelBackend]] = {
    b.name: b for b in (NvidiaBackend, AscendBackend, HygonDcuBackend,
                        MooreThreadsBackend, MetaxBackend)
}

_CACHED: Optional[AccelBackend] = None


def detect(refresh: bool = False) -> AccelBackend:
    """Return this host's accelerator backend (cached per process)."""
    global _CACHED
    if _CACHED is not None and not refresh:
        return _CACHED
    forced = os.environ.get(ACCEL_ENV)
    if forced:
        if forced not in BACKENDS:
            raise ValueError(f"{ACCEL_ENV}={forced!r}: unknown backend "
                             f"(expected one of {sorted(BACKENDS)})")
        _CACHED = BACKENDS[forced]()
        return _CACHED
    for cls in BACKENDS.values():
        b = cls()
        if b.available() and b.query():
            _CACHED = b
            return b
    _CACHED = NvidiaBackend()
    return _CACHED


def reset_cache() -> None:
    global _CACHED
    _CACHED = None
