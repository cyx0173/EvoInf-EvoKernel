"""Moore Threads MUSA backend (``mthreads-gmi``; mt-container-toolkit runtime).
Static-tested stub: verify the parser and docker flags on real hardware."""

from __future__ import annotations

import re
from typing import List, Optional

from .. import base as _base
from ..base import AccelBackend, CardInfo, CardModel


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
        return self.parse_table(_base.run_cli([self.cli]))

    def describe(self) -> Optional[CardModel]:
        out = _base.run_cli([self.cli])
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
