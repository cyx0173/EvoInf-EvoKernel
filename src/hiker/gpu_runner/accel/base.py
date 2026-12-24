"""Vendor-neutral accelerator backend contract.

Every hardware vendor is one :class:`AccelBackend` subclass registered in
``accel/backends/__init__.py``. The scheduler, the exec runner and the agent
container read everything vendor-specific from these attributes / methods; no
call site should test a backend name.

To add a vendor, copy ``backends/_template.py`` to ``backends/<name>.py``, fill
in the attributes and parsers, and add the class to ``BACKEND_CLASSES``. See
``docs/hardware_backends.md`` for the registration checklist.
"""

from __future__ import annotations

import abc
import dataclasses
import re
import shutil
import subprocess
from typing import Dict, List, Optional, Sequence, Tuple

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
    #: Threshold for "occupied" in MB. NVIDIA empty card is ~10 MB -> 1024; an Ascend
    #: 910C empty die already holds ~3 GB (driver/framework reservation) -> 6144.
    occupied_mb: int = 1024

    @property
    def occupied(self) -> bool:
        return self.n_procs > 0 or self.mem_used_mb > self.occupied_mb


@dataclasses.dataclass
class CardModel:
    """What the task brief tells the agent about the hardware."""

    name: str              # Model name reported by the driver
    arch: str              # e.g. "SM100", "Ascend910"
    mem_gb: Optional[int] = None
    count: int = 0


def _run(cmd: Sequence[str], timeout: int = 30) -> str:
    """Run a vendor CLI and return stdout; any failure returns "" (never raises)."""
    try:
        return subprocess.run(list(cmd), capture_output=True, text=True,
                              timeout=timeout).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def run_cli(cmd: Sequence[str], timeout: int = 30) -> str:
    """Call the currently registered ``accel._run``.

    Backends go through this indirection so a test (or caller) can monkeypatch
    ``accel._run`` in one place and affect every vendor.
    """
    from . import _run as fn
    return fn(cmd, timeout)


def _num(s: str) -> Optional[int]:
    m = re.search(r"-?\d+(?:\.\d+)?", s or "")
    return int(float(m.group())) if m else None


class AccelBackend(abc.ABC):
    """Vendor adapter. Subclasses override the class attributes and the parsers."""

    # ---- identity / detection ----
    #: Short name used by ``HIKER_ACCEL`` and in logs.
    name: str = ""
    #: Human-readable vendor name.
    vendor: str = ""
    #: Management CLI whose presence on PATH signals this vendor.
    cli: str = ""
    #: Env var that limits a host process / container to one card.
    visible_devices_env: str = ""
    #: Additional names a stale visible-devices value may arrive under; they are cleared
    #: before the backend's own variable is set in an exec container.
    extra_visible_env_vars: tuple = ()
    #: Verified on real hardware?
    verified: bool = False
    #: The fallback backend when detection finds nothing (NVIDIA, for backwards compat).
    is_default: bool = False

    # ---- images / profiling / scheduling ----
    #: Default agent / eval container images for this vendor.
    agent_image: str = ""
    eval_image: str = ""
    #: Profiler executables (a profiler wrapping an eval command stays "dev").
    profilers: tuple = ()
    #: "occupied" memory threshold in MB (see CardInfo.occupied_mb).
    occupied_mb: int = 1024

    # ---- agent workspace container (infra/container.py) ----
    #: Docker ``--runtime`` for the agent container ("" = image/dockerd default).
    agent_runtime: str = ""
    #: Default ``--dns`` for the agent container (``HIKER_AGENT_DNS`` overrides; "" = none).
    agent_dns: str = ""
    #: Whether the agent image entrypoint requires FLASHINFER_TRACE_DIR and the benchmark
    #: repo mount. False for vendors whose images do not depend on SOL-ExecBench.
    requires_bench_env: bool = True
    #: Whether the dev container may get ``--cap-add SYS_ADMIN`` (``HIKER_DEV_CAP_ADD=0``
    #: still turns it off globally, for hosted docker daemons that reject capabilities).
    supports_cap_add: bool = True
    #: Vendor-specific skill directory names under ``skills/``; other vendors' skill
    #: directories are hidden from the agent container.
    skills: tuple = ()
    #: Extra host directories (each holding a SKILL.md) to mount as skills into the agent
    #: container. For external vendor plugins whose skill docs do not live in repo ``skills/``.
    skill_sources: tuple = ()
    #: Extra env var names allowed through into exec containers (runtime, allocator,
    #: collective, visible-device aliases, ...).
    extra_env: tuple = ()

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
        index is always 0."""
        return {self.visible_devices_env: "0"} if self.visible_devices_env else {}

    def host_env(self, index: int) -> Dict[str, str]:
        """Env vars that pin a host process (``direct`` backend) to card ``index``."""
        return {self.visible_devices_env: str(index)} if self.visible_devices_env else {}

    def brief(self, model: CardModel) -> Tuple[str, str]:
        """``(arch heading, note)`` for the task brief (SPEC.md hardware line).

        Default is the arch string with no extra note; a vendor can override to add
        architecture-specific guidance for the agent.
        """
        return model.arch, ""
