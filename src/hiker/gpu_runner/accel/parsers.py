"""Reusable card-query parsers for external accelerator plugins.

A plugin JSON can select one of these presets instead of writing a parser by hand.
Every parser takes the vendor CLI's stdout and returns a sorted list of ``CardInfo``
(empty list on unparseable input; never raises).
"""

from __future__ import annotations

import re
from typing import List, Optional

from .base import CardInfo, _num


def parse_csv5(text: str) -> List[CardInfo]:
    """Lines of ``index,free,used,total,util`` (MiB / percent), one card per line."""
    cards = []
    for line in (text or "").strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) != 5:
            continue
        try:
            i, free, used, total, util = (int(float(p)) for p in parts)
        except ValueError:
            continue
        cards.append(CardInfo(i, free, used, total, util))
    return sorted(cards, key=lambda c: c.index)


_GMI_ROW = re.compile(
    r"^\|\s*(\d+)\s+(.+?)\s*\|.*?(\d+)\s*MiB\s*/\s*(\d+)\s*MiB.*?(\d+)\s*%")


def parse_gmi_table(text: str) -> List[CardInfo]:
    """nvidia-smi-like table (``used MiB / total MiB`` and ``util%`` per row)."""
    cards = []
    for line in (text or "").splitlines():
        m = _GMI_ROW.match(line)
        if m:
            idx, _name, used, total, util = m.groups()
            cards.append(CardInfo(int(idx), int(total) - int(used), int(used),
                                  int(total), int(util)))
    return sorted(cards, key=lambda c: c.index)


def parse_rocm_csv(text: str) -> List[CardInfo]:
    """``rocm-smi --showmeminfo vram --showuse --csv``-style output (hy-smi)."""
    lines = [ln.strip() for ln in (text or "").strip().splitlines() if ln.strip()]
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
            idx = _num(p[i_dev])
            total = int(p[i_tot]) // (1 << 20)
            used = int(p[i_used]) // (1 << 20)
            util = _num(p[i_use]) or 0
        except (IndexError, ValueError, TypeError):
            continue
        if idx is None:
            continue
        cards.append(CardInfo(idx, total - used, used, total, util))
    return sorted(cards, key=lambda c: c.index)


#: Preset name -> parser callable (also the accepted values of ``query.parser``).
PARSER_PRESETS = {
    "csv5": parse_csv5,
    "gmi_table": parse_gmi_table,
    "rocm_csv": parse_rocm_csv,
}
