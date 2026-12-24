"""Accelerator backend registry.

This is the single registration point for a new hardware vendor: add its module
under ``accel/backends/`` and put the class in ``BACKEND_CLASSES``. The order is
also the auto-detection order (first backend whose CLI is present and reports at
least one card wins, unless ``HIKER_ACCEL`` forces one).
"""

from .ascend import AscendBackend
from .hygon import HygonDcuBackend
from .metax import MetaxBackend
from .moore import MooreThreadsBackend
from .nvidia import NvidiaBackend

BACKEND_CLASSES = (
    NvidiaBackend,
    AscendBackend,
    HygonDcuBackend,
    MooreThreadsBackend,
    MetaxBackend,
)

__all__ = [
    "BACKEND_CLASSES",
    "AscendBackend",
    "HygonDcuBackend",
    "MetaxBackend",
    "MooreThreadsBackend",
    "NvidiaBackend",
]
