"""NVIDIA CUDA backend (verified end to end on SM100 GPUs)."""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from .. import base as _base
from ..base import AccelBackend, CardInfo, CardModel

# Compute capability major version -> (architecture name, one-line hint for the agent).
_ARCH = {
    "9": ("Hopper", "Has WGMMA/TMA; no tcgen05/TMEM; cuTile is unavailable."),
    "10": ("Blackwell", "Has tcgen05/TMEM/TMA; Hopper's WGMMA is unavailable on this generation."),
}


class NvidiaBackend(AccelBackend):
    name = "nvidia"
    vendor = "NVIDIA"
    cli = "nvidia-smi"
    visible_devices_env = "CUDA_VISIBLE_DEVICES"
    verified = True
    is_default = True
    agent_image = "hiker-agent:cutedsl4.6.3-iket4.6.3-tilelang0.1.11-triton3.7.0-fb.beta-agy1.5.30"
    eval_image = "hiker-eval:cutedsl4.4.2-tilelang0.1.11-triton3.7.0-fb.beta-agy1.5.30"
    profilers = ("run-iket", "ncu", "nsys")
    skills = ("iket-profiling-skill", "KernelWiki", "ncu-report-skill")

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
            _base.run_cli([self.cli,
                  "--query-gpu=index,memory.free,memory.used,memory.total,utilization.gpu",
                  "--format=csv,noheader,nounits"]),
            _base.run_cli([self.cli, "--query-gpu=index,uuid", "--format=csv,noheader"]),
            _base.run_cli([self.cli, "--query-compute-apps=gpu_uuid,pid", "--format=csv,noheader"]),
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
        mem_mb = _base._num(mem)
        return CardModel(name=name, arch=arch,
                         mem_gb=round(mem_mb / 1024) if mem_mb else None, count=len(rows))

    def describe(self) -> Optional[CardModel]:
        return self.parse_describe(_base.run_cli(
            [self.cli, "--query-gpu=name,compute_cap,memory.total",
             "--format=csv,noheader,nounits"]))

    def docker_device_args(self, index: int) -> List[str]:
        return ["--gpus", f"device={index}"]

    def brief(self, model: CardModel) -> Tuple[str, str]:
        head, note = model.arch, ""
        if model.arch.startswith("SM"):
            cap = model.arch[2:]
            family, note = _ARCH.get(cap[:-1], ("", ""))
            head = f"{family}, {model.arch}" if family else model.arch
        return head, note
