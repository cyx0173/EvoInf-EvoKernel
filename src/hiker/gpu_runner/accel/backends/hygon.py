"""Hygon DCU backend (``hy-smi``, ROCm/DTK compatible). Static-tested stub:
verify the parser and docker flags on real hardware before relying on it."""

from __future__ import annotations

from typing import List, Optional

from .. import base as _base
from ..base import AccelBackend, CardInfo, CardModel


class _RocmLikeBackend(AccelBackend):
    """Shared parser for vendors whose SMI mimics ``rocm-smi`` CSV output."""

    visible_devices_env = "HIP_VISIBLE_DEVICES"

    @staticmethod
    def parse_csv(text: str) -> List[CardInfo]:
        """Parse ``--showmeminfo vram --showuse --csv``-style output:
        header ``device,GPU use (%),VRAM Total Memory (B),VRAM Total Used Memory (B)``."""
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
        cards = []
        for ln in lines[1:]:
            p = [x.strip() for x in ln.split(",")]
            try:
                idx = _base._num(p[i_dev])
                total = int(p[i_tot]) // (1 << 20)
                used = int(p[i_used]) // (1 << 20)
                util = _base._num(p[i_use]) or 0
            except (IndexError, ValueError, TypeError):
                continue
            if idx is None:
                continue
            cards.append(CardInfo(idx, total - used, used, total, util))
        return sorted(cards, key=lambda c: c.index)

    def query(self) -> List[CardInfo]:
        cmd = [self.cli, "--showmeminfo", "vram", "--showuse", "--csv"]
        return self.parse_csv(_base.run_cli(cmd))

    def describe(self) -> Optional[CardModel]:
        cards = self.query()
        if not cards:
            return None
        name = _base.run_cli([self.cli, "--showproductname"]).strip().splitlines()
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
    """Hygon DCU (``hy-smi``, ROCm/DTK compatible)."""

    name = "hygon"
    vendor = "Hygon DCU"
    cli = "hy-smi"
    extra_env = ("DCU_VISIBLE_DEVICES", "ROCR_VISIBLE_DEVICES", "PYTORCH_ROCM_ARCH")
