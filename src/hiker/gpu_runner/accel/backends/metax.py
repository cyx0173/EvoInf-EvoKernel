"""MetaX GPU backend (``mx-smi``; MACA software stack). Static-tested stub: verify the
parser and docker flags on real hardware."""

from __future__ import annotations

from typing import List

from .moore import _GmiTableBackend


class MetaxBackend(_GmiTableBackend):
    """MetaX GPU (``mx-smi``; MACA software stack)."""

    name = "metax"
    vendor = "MetaX"
    cli = "mx-smi"
    visible_devices_env = "CUDA_VISIBLE_DEVICES"   # MACA keeps the CUDA-compatible name

    def docker_device_args(self, index: int) -> List[str]:
        return ["--device", "/dev/mxcd", "--device", f"/dev/dri/card{index}",
                "--group-add", "video"]
