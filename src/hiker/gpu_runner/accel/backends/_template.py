"""Template for a new accelerator vendor backend.

Two ways to install it:

* external plugin (recommended, no repo edit): copy to
  ``~/.config/hiker/accel.d/<vendor>.py`` (or ``/etc/hiker/accel.d/`` or a dir in
  ``HIKER_ACCEL_PLUGIN_DIR``). The class is auto-registered by ``name``; see
  ``docs/hardware_plugin.md``.
* in-repo backend: copy to ``backends/<vendor>.py`` and add the class to
  ``BACKEND_CLASSES`` in ``backends/__init__.py``.

Registration checklist (see also docs/hardware_backends.md):

  1. identity / detection
       name, vendor, cli, visible_devices_env, extra_visible_env_vars
  2. card query / describe
       query() -> List[CardInfo], describe() -> Optional[CardModel]
  3. docker device exposure + env
       docker_device_args(index), container_env(index), host_env(index)
  4. images / profiling / occupancy
       agent_image, eval_image, profilers, occupied_mb
  5. agent workspace container behaviour
       agent_runtime, agent_dns, requires_bench_env, supports_cap_add,
       skills, skill_sources, extra_env
  6. optional brief hint
       brief(model) -> (arch heading, note)
  7. tests
       parser / docker flags / adaptation tests in tests/test_accel*.py
  8. hardware verification
       HIKER_ACCEL=<name> hiker gpus; gpu-run inside container -> device_count()==1;
       agent container starts with the vendor's skills and hiker CLI.

The class below is intentionally not registered in BACKEND_CLASSES.
"""

from __future__ import annotations

from typing import List, Optional

from ..base import AccelBackend, CardInfo, CardModel, run_cli


class ExampleBackend(AccelBackend):
    # ---- 1. identity / detection ----
    name = "example"
    vendor = "Example Vendor"
    cli = "example-smi"
    visible_devices_env = "EXAMPLE_VISIBLE_DEVICES"
    extra_visible_env_vars = ()
    verified = False
    is_default = False

    # ---- 4. images / profiling / occupancy ----
    agent_image = "example-agent:latest"
    eval_image = "example-eval:latest"
    profilers = ()
    occupied_mb = 1024

    # ---- 5. agent workspace container ----
    agent_runtime = ""          # e.g. "runc" if the host default runtime touches cards
    agent_dns = ""              # e.g. "223.5.5.5" if bridge DNS does not resolve
    requires_bench_env = True   # False if the eval image does not need SOL-ExecBench
    supports_cap_add = True     # False if the docker daemon rejects capabilities
    skills = ()                 # directory names under repo skills/ for this vendor
    skill_sources = ()          # extra host skill dirs (each with SKILL.md), mounted as skills
    extra_env = ()              # env vars allowed through to exec containers

    # ---- 2. query / describe ----
    @staticmethod
    def parse_smi(text: str) -> List[CardInfo]:
        """Parse the vendor CLI output into CardInfo rows (static, unit-testable)."""
        return []

    def query(self) -> List[CardInfo]:
        return self.parse_smi(run_cli([self.cli, "info"]))

    def describe(self) -> Optional[CardModel]:
        cards = self.query()
        if not cards:
            return None
        return CardModel(name=self.vendor, arch=self.name, mem_gb=cards[0].mem_total_mb // 1024,
                         count=len(cards))

    # ---- 3. containers ----
    def docker_device_args(self, index: int) -> List[str]:
        return ["--device", f"/dev/example{index}"]
