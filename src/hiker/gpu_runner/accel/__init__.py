"""Accelerator backends: detect which kind of compute card this host has.

hiker's scheduler (``policy`` / ``client.lease`` / ``runner``) only needs a few things
from a card vendor:

1. **query**   -- list the cards with index, memory and utilization;
2. **describe** -- a model name / architecture string for the task brief (SPEC.md);
3. **docker**  -- the ``docker create`` flags that expose exactly one card;
4. **visible-devices env** -- the variable that pins a host process to one card
   (used by the ``direct`` backend).

Each vendor is one :class:`AccelBackend` subclass under ``accel/backends/`` and is
registered in ``backends.BACKEND_CLASSES``. ``docs/hardware_backends.md`` is the
registration checklist. A new vendor should not require edits anywhere else in
``gpu_runner`` / ``infra``.

Selection order: ``HIKER_ACCEL=<name>`` if set (fail loudly on an unknown name),
otherwise the first backend whose management CLI is on ``PATH`` and reports at
least one card, otherwise the default backend (NVIDIA, so behavior on a
misconfigured host is unchanged: an empty card list, which makes every lease wait
and time out visibly).
"""

from __future__ import annotations

import importlib.util
import os
import pathlib
import shutil  # noqa: F401  (re-exported for tests / callers that monkeypatch it)
import subprocess  # noqa: F401  (same)
import sys
from typing import Dict, Optional, Type

from . import base as base
from .backends import (
    BACKEND_CLASSES,
    AscendBackend,
    HygonDcuBackend,
    MetaxBackend,
    MooreThreadsBackend,
    NvidiaBackend,
)
from .base import ACCEL_ENV, AccelBackend, CardInfo, CardModel, _num, _run, run_cli

#: Registered backends by short name. Order is the auto-detection order.
BACKENDS: Dict[str, Type[AccelBackend]] = {b.name: b for b in BACKEND_CLASSES}

_CACHED: Optional[AccelBackend] = None


#: Env var pointing at external plugin directories (``os.pathsep``-separated).
PLUGIN_ENV = "HIKER_ACCEL_PLUGIN_DIR"

#: Built-in + default external plugin directories. Later directories override earlier ones
#: (same backend name replaces the class in place).
PLUGIN_DIRS = (
    "/etc/hiker/accel.d",
    os.path.expanduser("~/.config/hiker/accel.d"),
)

_PLUGINS_LOADED = False


def register_backend(cls: Type[AccelBackend], *, override: bool = True) -> None:
    """Register a backend class. Plugins call this (or it is auto-detected from the file)."""
    global BACKEND_CLASSES
    if not (isinstance(cls, type) and issubclass(cls, AccelBackend)):
        raise TypeError("register_backend expects an AccelBackend subclass")
    if not getattr(cls, "name", ""):
        raise ValueError("backend class must set a non-empty name")
    existing = BACKENDS.get(cls.name)
    if existing is not None and existing is not cls:
        if not override:
            raise ValueError(f"backend {cls.name!r} is already registered")
        BACKEND_CLASSES = tuple(cls if c.name == cls.name else c for c in BACKEND_CLASSES)
    elif existing is None:
        BACKEND_CLASSES = (*tuple(BACKEND_CLASSES), cls)
    BACKENDS[cls.name] = cls


def unregister_backend(name: str) -> None:
    """Remove a registered backend (mostly for tests / reloading plugins)."""
    global BACKEND_CLASSES
    if name in BACKENDS:
        del BACKENDS[name]
        BACKEND_CLASSES = tuple(c for c in BACKEND_CLASSES if c.name != name)


def plugin_dirs() -> list:
    """Existing plugin directories, lowest priority first (env override dirs last)."""
    dirs = list(PLUGIN_DIRS)
    for d in (os.environ.get(PLUGIN_ENV) or "").split(os.pathsep):
        if d:
            dirs.append(d)
    return [d for d in dirs if os.path.isdir(d)]


def load_plugins(refresh: bool = False) -> None:
    """Import every ``*.py`` under :func:`plugin_dirs` and register its backend classes.

    A plugin file may call :func:`register_backend` itself; otherwise every
    ``AccelBackend`` subclass defined in the module with a non-empty ``name`` is
    registered automatically. A broken plugin logs a warning and is skipped.
    """
    global _PLUGINS_LOADED
    if _PLUGINS_LOADED and not refresh:
        return
    _PLUGINS_LOADED = True
    for d in plugin_dirs():
        for path in sorted(pathlib.Path(d).glob("*.py")):
            if path.name.startswith("_"):
                continue
            name = f"hiker_accel_plugin_{path.stem}_{abs(hash(str(path)))}"
            try:
                spec = importlib.util.spec_from_file_location(name, path)
                mod = importlib.util.module_from_spec(spec)
                sys.modules[name] = mod
                spec.loader.exec_module(mod)
            except Exception as e:
                print(f"[accel] failed to load plugin {path}: {type(e).__name__}: {e}",
                      file=sys.stderr)
                continue
            for obj in vars(mod).values():
                if (isinstance(obj, type) and obj is not AccelBackend
                        and issubclass(obj, AccelBackend)
                        and getattr(obj, "__module__", "") == mod.__name__
                        and getattr(obj, "name", "")
                        and BACKENDS.get(obj.name) is not obj):
                    try:
                        register_backend(obj, override=True)
                    except Exception as e:
                        print(f"[accel] plugin {path}: {e}", file=sys.stderr)


def backend_name(fam: Optional[str] = None) -> str:
    """Short backend name: the explicit ``fam`` if given, else the detected one."""
    load_plugins()
    return fam or detect().name


def default_image(purpose: str, fam: Optional[str] = None) -> str:
    """Default agent / eval image for a backend (``purpose`` is ``"agent"`` or ``"eval"``)."""
    b = BACKENDS[backend_name(fam)]()
    return b.agent_image if purpose == "agent" else b.eval_image


def profilers(fam: Optional[str] = None) -> tuple:
    """Profiler executables of a backend."""
    return BACKENDS[backend_name(fam)]().profilers


def visible_env(index: int, fam: Optional[str] = None) -> Dict[str, str]:
    """Env for a docker exec container: only card ``index`` visible."""
    return BACKENDS[backend_name(fam)]().container_env(index)


def visible_env_vars() -> tuple:
    load_plugins()
    """Every visible-device variable name any registered backend may use.

    Exec containers clear these before setting the active backend's own value, so a
    stale variable from another vendor/launcher cannot leak in.
    """
    out = []
    for cls in BACKEND_CLASSES:
        if cls.visible_devices_env:
            out.append(cls.visible_devices_env)
        out.extend(cls.extra_visible_env_vars)
    return tuple(dict.fromkeys(out))


def env_vars() -> tuple:
    """All vendor-owned env var names (visible-device + extra_env) for the allowlist."""
    load_plugins()
    out = list(visible_env_vars())
    for cls in BACKEND_CLASSES:
        out.extend(cls.extra_env)
    return tuple(dict.fromkeys(out))


def detect(refresh: bool = False) -> AccelBackend:
    """Return this host's accelerator backend (cached per process)."""
    global _CACHED
    load_plugins()
    if _CACHED is not None and not refresh:
        return _CACHED
    forced = os.environ.get(ACCEL_ENV)
    if forced:
        if forced not in BACKENDS:
            raise ValueError(f"{ACCEL_ENV}={forced!r}: unknown backend "
                             f"(expected one of {sorted(BACKENDS)})")
        _CACHED = BACKENDS[forced]()
        return _CACHED
    for cls in BACKEND_CLASSES:
        b = cls()
        if b.available() and b.query():
            _CACHED = b
            return b
    fallback = next((cls for cls in BACKEND_CLASSES if cls.is_default), BACKEND_CLASSES[0])
    _CACHED = fallback()
    return _CACHED


def reset_cache() -> None:
    global _CACHED
    _CACHED = None


__all__ = [
    "ACCEL_ENV",
    "BACKENDS",
    "BACKEND_CLASSES",
    "PLUGIN_DIRS",
    "PLUGIN_ENV",
    "AccelBackend",
    "AscendBackend",
    "CardInfo",
    "CardModel",
    "HygonDcuBackend",
    "MetaxBackend",
    "MooreThreadsBackend",
    "NvidiaBackend",
    "_num",
    "_run",
    "backend_name",
    "default_image",
    "detect",
    "env_vars",
    "load_plugins",
    "plugin_dirs",
    "profilers",
    "register_backend",
    "reset_cache",
    "run_cli",
    "unregister_backend",
    "visible_env",
    "visible_env_vars",
]

# Load external plugins once at import so runner.ENV_ALLOW and friends include them.
load_plugins()
