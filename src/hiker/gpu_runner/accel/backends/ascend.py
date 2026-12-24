"""Huawei Ascend NPU backend (``npu-smi``; ascend-docker-runtime).

Verified on 910C (8 NPU x 2 dies = 16 logical devices, ``npu-smi 25.5.0``). Device
indices are per die, numbered by ``(npu, chip)`` in table order -- not per physical
card. ``npu-smi info`` prints two lines per die::

    | 0     Ascend910   | OK | 168.7  41  0 / 0 |
    | 0     0           | 0000:9D:00.0 | 0  0 / 0  3224 / 65536 |

The second line has two ``used / total`` groups: DDR (always 0/0) then HBM (the real
device memory -- the last group). A second table lists processes, one line per
process: ``| 0  0 | 440066 | VLLMWorker_DP | 59793 |``; split the text at its
``Process id`` header, because a process row looks almost like a die row.
"""

from __future__ import annotations

import os
import re
from typing import Dict, List, Optional

from .. import base as _base
from ..base import AccelBackend, CardInfo, CardModel


class AscendBackend(AccelBackend):
    name = "ascend"
    vendor = "Huawei Ascend"
    cli = "npu-smi"
    visible_devices_env = "ASCEND_VISIBLE_DEVICES"
    extra_visible_env_vars = ("ASCEND_RT_VISIBLE_DEVICES",)
    verified = True
    agent_image = "solx-agent-ascend:cann921-claude2.1.326"
    eval_image = "solx-eval-ascend:vllm034-cann930"
    profilers = ("msprof", "msopprof")
    occupied_mb = 6144
    skills = ("Ascend-KernelWiki-Q", "ascend-msprof-report-skill")
    # The agent container never touches an NPU: on 910C the dockerd's default runtime is
    # ascend, so pin runc. The host DNS does not resolve external names inside a docker
    # bridge network, so give a public DNS (HIKER_AGENT_DNS overrides).
    agent_runtime = "runc"
    agent_dns = "223.5.5.5"
    # The Ascend images do not hard-require SOL-ExecBench's FLASHINFER_TRACE_DIR.
    requires_bench_env = False
    # The platform-hosted dockerd rejects any capability setting
    # ("invalid create request: linux capabilities setting is not supported"); dev is
    # still root and timing/msprof work without SYS_ADMIN.
    supports_cap_add = False
    extra_env = ("ASCEND_HOME_PATH", "TORCH_NPU_ALLOC_CONF", "HCCL_WHITELIST_DISABLE")

    _DEV_HEAD = re.compile(r"^\|\s*(\d+)\s+(\S+)\s*\|\s*(\S+)\s*\|")
    _DEV_BODY = re.compile(r"^\|\s*(\d+)\s+(\d+)\s*\|\s*(\S+)\s*\|\s*(\d+)(.*)$")
    _MEM_PAIR = re.compile(r"(\d+)\s*/\s*(\d+)")
    _PROC_TABLE = re.compile(r"\|\s*Process id\s*\|")
    _PROC_ROW = re.compile(r"^\|\s*(\d+)\s+(\d+)\s*\|\s*(\d+)\s*\|")

    @classmethod
    def _parse_rows(cls, text: str) -> List[Dict[str, object]]:
        """Per-die records: index (table order), npu, chip, name, util_pct, used, total, n_procs."""
        lines = text.splitlines()
        cut = next((i for i, ln in enumerate(lines) if cls._PROC_TABLE.search(ln)), len(lines))
        rows: List[Dict[str, object]] = []
        cur: Optional[Dict[str, object]] = None
        for ln in lines[:cut]:
            head = cls._DEV_HEAD.match(ln)
            if head and not cls._DEV_BODY.match(ln):
                cur = {"npu": int(head.group(1)), "name": head.group(2)}
                continue
            body = cls._DEV_BODY.match(ln)
            if body and cur is not None:
                pairs = cls._MEM_PAIR.findall(body.group(5))
                if not pairs:
                    continue
                used, total = (int(v) for v in pairs[-1])   # last group = HBM
                rows.append({"index": len(rows), "npu": cur["npu"], "chip": int(body.group(1)),
                             "name": cur["name"], "util_pct": int(body.group(4)),
                             "used": used, "total": total, "n_procs": 0})
        by_key = {(r["npu"], r["chip"]): r["index"] for r in rows}
        for ln in lines[cut:]:
            m = cls._PROC_ROW.match(ln)
            if m:
                idx = by_key.get((int(m.group(1)), int(m.group(2))))
                if idx is not None:
                    rows[idx]["n_procs"] += 1
        return rows

    @classmethod
    def parse_info(cls, text: str) -> List[CardInfo]:
        return [CardInfo(int(r["index"]), max(int(r["total"]) - int(r["used"]), 0),
                         int(r["used"]), int(r["total"]), int(r["util_pct"]),
                         int(r["n_procs"]), occupied_mb=cls.occupied_mb)
                for r in cls._parse_rows(text)]

    @classmethod
    def parse_model(cls, text: str) -> Optional[CardModel]:
        rows = cls._parse_rows(text)
        if not rows:
            return None
        name = str(rows[0]["name"])
        return CardModel(name=f"Ascend {name}", arch=f"Ascend{name}",
                         mem_gb=round(int(rows[0]["total"]) / 1024), count=len(rows))

    def query(self) -> List[CardInfo]:
        return self.parse_info(_base.run_cli([self.cli, "info"]))

    def describe(self) -> Optional[CardModel]:
        return self.parse_model(_base.run_cli([self.cli, "info"]))

    def docker_device_args(self, index: int) -> List[str]:
        """910C (verified): ``--runtime ascend --device /dev/davinci<N>`` plus the
        machine-wide management nodes and ``--group-add <davinci gid>`` (a non-root
        runtime user outside that group gets ``device_count() == 0``)."""
        node = f"/dev/davinci{index}"
        flags = ["--runtime", "ascend", "--device", node]
        for n in ("/dev/davinci_manager", "/dev/devmm_svm", "/dev/hisi_hdc"):
            if os.path.exists(n):
                flags += ["--device", n]
        try:
            gid = os.stat(node).st_gid
        except OSError:
            gid = None
        if gid is not None:
            flags += ["--group-add", str(gid)]
        return flags

    def container_env(self, index: int) -> Dict[str, str]:
        """910C (verified): ``ASCEND_VISIBLE_DEVICES`` takes the **host chip number**; the
        runtime does not renumber. ``0`` would also expose host die 0, giving
        ``device_count() == 2`` with ``npu:0`` being a die that was not leased."""
        return {self.visible_devices_env: str(index)}

    def host_env(self, index: int) -> Dict[str, str]:
        return {"ASCEND_VISIBLE_DEVICES": str(index), "ASCEND_RT_VISIBLE_DEVICES": str(index)}
