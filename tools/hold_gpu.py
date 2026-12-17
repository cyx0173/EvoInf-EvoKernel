#!/usr/bin/env python3
"""Hold a GPU's lease to **temporarily remove it from the usable pool**; release on recovery.

Use this when a GPU is unresponsive and cannot be reset safely. On NVSwitch
systems, `nvidia-fabricmanager` can hold every GPU and block `--gpu-reset`.
Stopping Fabric Manager can disrupt communication for all running experiments.

Why holding the lease is enough: `lease()` in `gpu_runner/client.py` does
`flock(LOCK_EX|LOCK_NB)` on each candidate GPU and moves on to the next one if it cannot lock.
So as long as someone keeps holding `gpuN.lease`, seed / official evaluation / selftest /
gpu-run will **never** pick it again -- no need to restart hiker-gpud, no need to edit
run.yaml, and running runs are unaffected.

Recovery criterion: no processes **and** util has dropped **and** the clock is back at the
target (default 1500). Once that holds `--stable-checks` times in a row, release the lease
and exit.

Usage (from the repo root):
    python tools/hold_gpu.py 1                     # hold GPU1, release automatically on recovery
    python tools/hold_gpu.py 1 --relock            # also try -lgc each round (may bring it back)
    python tools/hold_gpu.py 1 --max-hours 12      # hold at most this long, then release regardless
In the background: `setsid nohup python tools/hold_gpu.py 1 --relock > /tmp/hold_gpu1.log 2>&1 &`
Release: `kill <pid>` (SIGTERM releases the lease before exiting).
"""
from __future__ import annotations

import argparse
import fcntl
import pathlib
import signal
import subprocess
import sys
import time

LEASE_DIR = pathlib.Path("/tmp/hiker-gpu-leases")


def smi(idx: int, fields: str) -> list:
    r = subprocess.run(["nvidia-smi", "-i", str(idx), f"--query-gpu={fields}",
                        "--format=csv,noheader,nounits"], capture_output=True, text=True)
    return [x.strip() for x in (r.stdout.strip().split(",") if r.returncode == 0 else [])]


def n_procs(idx: int) -> int:
    r = subprocess.run(["nvidia-smi", "-i", str(idx), "--query-compute-apps=pid",
                        "--format=csv,noheader"], capture_output=True, text=True)
    return len([x for x in r.stdout.splitlines() if x.strip()])


def log(msg: str) -> None:
    print(f"[hold_gpu {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}] {msg}", flush=True)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("gpu", type=int)
    ap.add_argument("--target-mhz", type=int, default=1500)
    ap.add_argument("--poll", type=float, default=60.0)
    ap.add_argument("--stable-checks", type=int, default=3,
                    help="consecutive healthy checks required before releasing")
    ap.add_argument("--max-hours", type=float, default=24.0)
    ap.add_argument("--relock", action="store_true",
                    help="try -lgc once per round; may bring the GPU back")
    a = ap.parse_args(argv)

    path = LEASE_DIR / f"gpu{a.gpu}.lease"
    if not path.exists():
        LEASE_DIR.mkdir(parents=True, exist_ok=True)
        path.touch()
    fh = open(path, "r+")                              # noqa: SIM115 -- must be held for the whole lifetime
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        log(f"GPU{a.gpu} lease is held by someone else (a job is running); "
            "not holding it now, retry later")
        return 1

    released = {"done": False}

    def release(*_):
        if not released["done"]:
            released["done"] = True
            try:
                fcntl.flock(fh, fcntl.LOCK_UN)
                fh.close()
            except OSError:
                pass
            log(f"released GPU{a.gpu} lease")
        sys.exit(0)

    signal.signal(signal.SIGTERM, release)
    signal.signal(signal.SIGINT, release)

    util, clk = [*smi(a.gpu, "utilization.gpu,clocks.gr"), "?", "?"][:2]
    log(f"holding GPU{a.gpu} lease (currently util={util}% clk={clk}MHz; recovered only once "
        f"it has no processes); evaluation / selftest / gpu-run will no longer pick it")
    t0, good = time.time(), 0
    try:
        while time.time() - t0 < a.max_hours * 3600:
            time.sleep(a.poll)
            if a.relock:
                subprocess.run(["nvidia-smi", "-i", str(a.gpu), "-lgc",
                                f"{a.target_mhz},{a.target_mhz}"],
                               capture_output=True, text=True)
            vals = smi(a.gpu, "utilization.gpu,clocks.gr")
            if len(vals) < 2:
                continue
            u, c = int(float(vals[0])), int(float(vals[1]))
            ok = n_procs(a.gpu) == 0 and u < 10 and c == a.target_mhz
            good = good + 1 if ok else 0
            if good >= a.stable_checks:
                log(f"GPU{a.gpu} recovered (util={u}% clk={c}MHz, {good} checks in a row)"
                    " -> releasing")
                release()
            elif good == 0:
                log(f"GPU{a.gpu} still unhealthy: util={u}% clk={c}MHz procs={n_procs(a.gpu)}")
        log(f"reached --max-hours {a.max_hours}h, releasing the lease (the GPU may still be "
            f"broken; the next health check will report it again)")
    finally:
        release()
    return 0


if __name__ == "__main__":
    sys.exit(main())
