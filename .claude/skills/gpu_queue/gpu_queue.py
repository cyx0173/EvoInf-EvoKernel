#!/usr/bin/env python3
"""gpu_queue: render hiker-gpud logs (+ optional run dirs) as a GPU queue timeline PDF.

See SKILL.md in this directory.

Six panels sharing one time axis (UTC, 15-minute bins by default, binned by grant time):
  1. GPU grants        -- stacked: via gpud (selftest / submit precheck / gpu-run) vs
                          host-local lease (seed / official eval)
  2. New requests      -- when gpud received each request; overlaid with wait-limit give-ups
                          (gpud and broker side, both old and new log formats)
  3. Queue wait        -- p10-p90 band + p50 line + max dots; dashed = 60-minute client wait limit
  4. Occupancy/request -- same layout
  5. GPU busy %        -- total occupancy within a bin / (GPU count x bin width)
  6. In-flight         -- gpud requests sent but not finished (ran / timed out / rejected),
                          max per bin
Also prints a "last N hours vs the N hours before" text summary to stdout (for periodic checks).

Data rules:
- Only the **done lines** in the gpud log carry a GPU id; request / timeout / reject lines do not.
  So `--gpu` filters only the grant-related stats (panels 1/3/4/5); panels 2/6 always cover the
  whole gpud. With a single-GPU gpud the two coincide.
- Seed and official evals take leases directly on the host (launcher / broker) and are **not in
  the gpud log**; without `--run` the longest stretches on the GPU are missing. Their end time
  comes from `ts_eval_end` in submissions.csv (falling back to result.json's mtime).
- A gpud restart (a new "listen" line in the log) drops all waiting requests held in memory,
  so the in-flight count resets to zero at that moment.
"""

from __future__ import annotations

import argparse
import bisect
import csv
import dataclasses
import datetime as dt
import json
import pathlib
import re
import sys
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

UTC = dt.timezone.utc
CLIENT_WAIT_LIMIT_MIN = 60   # gpu_runner default wait_timeout=3600s: TimeoutError when it expires

# dataviz reference palette (light)
SURFACE, INK, INK2, GRID = "#fcfcfb", "#0b0b0b", "#52514e", "#e4e3de"
BLUE, ORANGE, AQUA, RED = "#2a78d6", "#eb6834", "#1baf7a", "#e34948"

# Legend sits right of the title (outside the axes) so it never covers data or mark labels
LEGEND = {"loc": "lower right", "bbox_to_anchor": (1.0, 1.0), "frameon": False, "ncol": 3,
          "fontsize": 8, "borderaxespad": 0.2}

_TS = r"\[gpud (\S+?)Z?\]"
RE_LISTEN = re.compile(_TS + r" listening on ")
RE_GPUS = re.compile(_TS + r" GPU range: (\S+)")
GPUS_ALL = "all"   # policy.describe(None)
RE_REQ = re.compile(_TS + r" request (.*)")
RE_DONE = re.compile(_TS + r" done gpu=(\S+) rc=(\S+) (\d+)s \(queued (\d+)s\)")
# Lease timeouts come in two formats: newer daemons log a done line "gpu=- rc=124 (queued Ns) ..."
# (never got a GPU, so no occupancy seconds); older ones let the TimeoutError fall through to the
# handler's catch-all and logged an "error: TimeoutError(...)" line.
RE_TIMEOUT = re.compile(_TS + r" (?:error: TimeoutError"
                        r"|done gpu=- rc=\S+ \(queued \d+s\))")
RE_END_OTHER = re.compile(_TS + r" (?:rejected|error):")
# Voided official evals: old brokers surfaced lease timeouts as a "broker error" line plus a
# traceback; newer ones log "done status=error ... error=...<lease timeout message>...".
RE_BROKER_EXC = re.compile(r"\[broker (\S+?)Z?\] "
                           r"(?:.*broker (?:error|exception)"
                           r"|.*done status=error "
                           r".*timed out waiting for a GPU lease)")


def parse_ts(s: str) -> dt.datetime:
    """'2026-10-27T13:35:38Z' / without Z / with offset -> aware UTC datetime."""
    t = dt.datetime.fromisoformat(s.strip().rstrip("Z"))
    return t.replace(tzinfo=UTC) if t.tzinfo is None else t.astimezone(UTC)


@dataclasses.dataclass(frozen=True)
class Grant:
    """One GPU grant: grant time, wait and occupancy seconds, source (gpud / host)."""
    t_grant: dt.datetime
    wait_s: float
    occ_s: float
    gpu: Optional[int]
    rc: str
    source: str

    @property
    def t_end(self) -> dt.datetime:
        return self.t_grant + dt.timedelta(seconds=self.occ_s)


@dataclasses.dataclass
class Request:
    t: dt.datetime
    purpose: str = ""
    cwd: str = ""
    cmd: str = ""


@dataclasses.dataclass
class GpudLog:
    requests: List[Request] = dataclasses.field(default_factory=list)
    grants: List[Grant] = dataclasses.field(default_factory=list)       # already filtered by --gpu
    ends: List[dt.datetime] = dataclasses.field(default_factory=list)   # all done lines, unfiltered
    timeouts: List[dt.datetime] = dataclasses.field(default_factory=list)
    other_ends: List[dt.datetime] = dataclasses.field(default_factory=list)
    restarts: List[dt.datetime] = dataclasses.field(default_factory=list)
    gpus: Optional[List[int]] = None   # GPU range from the latest startup; None = all / unknown


def _gpu_int(x: object) -> Optional[int]:
    """GPU id: a string in the log, an int in result.json; unrecognized (e.g. "None") -> None."""
    if isinstance(x, bool):
        return None
    try:
        return int(x)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def parse_gpud_log(lines: Iterable[str], gpu: Optional[int] = None) -> GpudLog:
    """Parse the gpud log line by line; unrecognized lines (tracebacks etc.) are skipped."""
    out = GpudLog()
    for line in lines:
        m = RE_DONE.match(line)
        if m:
            end = parse_ts(m.group(1))
            out.ends.append(end)
            g = _gpu_int(m.group(2))
            if gpu is None or g == gpu:
                occ = float(m.group(4))
                out.grants.append(Grant(end - dt.timedelta(seconds=occ), float(m.group(5)), occ,
                                        g, m.group(3), "gpud"))
            continue
        m = RE_REQ.match(line)
        if m:
            kv = dict(re.findall(r"(purpose|cwd|cmd)=(\S+)", m.group(2)))
            out.requests.append(Request(parse_ts(m.group(1)), kv.get("purpose", ""),
                                        kv.get("cwd", ""), kv.get("cmd", "")))
            continue
        m = RE_TIMEOUT.match(line)
        if m:
            out.timeouts.append(parse_ts(m.group(1)))
            continue
        m = RE_END_OTHER.match(line)
        if m:
            out.other_ends.append(parse_ts(m.group(1)))
            continue
        m = RE_LISTEN.match(line)
        if m:
            out.restarts.append(parse_ts(m.group(1)))
            continue
        m = RE_GPUS.match(line)
        if m:
            spec = m.group(2)
            out.gpus = (None if spec == GPUS_ALL
                        else [int(x) for x in spec.split(",") if x.isdigit()])
    return out


def _ledger_end_times(task_dir: pathlib.Path) -> Dict[str, dt.datetime]:
    """evals subdirectory name -> ts_eval_end of that eval in submissions.csv."""
    out: Dict[str, dt.datetime] = {}
    led = task_dir / "ledger" / "submissions.csv"
    if not led.exists():
        return out
    with open(led, newline="") as f:
        for r in csv.DictReader(f):
            if r.get("detail_csv") and r.get("ts_eval_end"):
                try:
                    out[pathlib.Path(r["detail_csv"]).parent.name] = parse_ts(r["ts_eval_end"])
                except ValueError:
                    continue
    return out


def host_grants(run_dir: pathlib.Path, gpu: Optional[int] = None) -> List[Grant]:
    """Grants for seed / official evals (host-local leases), read from tasks/*/evals/*/result.json.

    selftest-* and .presnap-* (submit precheck) go through gpud and are already in its log;
    skip them here to avoid double counting.
    """
    out: List[Grant] = []
    for task_dir in sorted(p for p in (run_dir / "tasks").glob("*") if p.is_dir()):
        ends = _ledger_end_times(task_dir)
        for rj in sorted(task_dir.glob("evals/*/result.json")):
            name = rj.parent.name
            if name.startswith(("selftest-", ".")):
                continue
            try:
                meta = json.loads(rj.read_text()).get("eval_meta") or {}
            except (OSError, json.JSONDecodeError):
                continue
            if "duration_s" not in meta:
                continue
            g = _gpu_int(meta.get("gpu"))
            if gpu is not None and g != gpu:
                continue
            end = ends.get(name) or dt.datetime.fromtimestamp(rj.stat().st_mtime, UTC)
            occ = float(meta["duration_s"])
            out.append(Grant(end - dt.timedelta(seconds=occ), float(meta.get("waited_s") or 0),
                             occ, g, str(meta.get("rc", "")), "host"))
    return out


def broker_exceptions(run_dir: pathlib.Path) -> List[dt.datetime]:
    """Times when an official-eval ticket was voided in broker.log: old format is a "broker
    error" line (usually a lease timeout), new format is a "status=error" done line carrying
    the lease timeout message."""
    p = run_dir / "broker.log"
    if not p.exists():
        return []
    return [parse_ts(m.group(1)) for m in map(RE_BROKER_EXC.match,
                                                p.read_text(errors="ignore").splitlines()) if m]


def launcher_start(run_dir: pathlib.Path) -> Optional[dt.datetime]:
    """Run start = timestamp of the first launcher.log line (earliest one for resumed runs)."""
    p = run_dir / "launcher.log"
    if not p.exists():
        return None
    for line in p.read_text(errors="ignore").splitlines():
        m = re.match(r"\[launcher (\S+?)Z?\]", line)
        if m:
            return parse_ts(m.group(1))
    return None


def parse_mark(spec: str) -> Tuple[dt.datetime, str]:
    """`--mark 2026-10-23T02:32:56Z=paused 8 runs` -> (time, label); the label is optional."""
    ts, _, label = spec.partition("=")
    return parse_ts(ts), label.strip()


def quantile(v: Sequence[float], p: float) -> float:
    """Nearest-rank quantile (no interpolation); returns nan for an empty sequence."""
    if not v:
        return float("nan")
    s = sorted(v)
    return s[min(len(s) - 1, int(p * len(s)))]


def busy_seconds(grants: Sequence[Grant], lo: dt.datetime, hi: dt.datetime) -> float:
    """Sum of overlap seconds of all grants with [lo, hi) (long jobs spanning bins are split)."""
    return sum(max(0.0, (min(g.t_end, hi) - max(g.t_grant, lo)).total_seconds()) for g in grants)


def in_flight_events(log: GpudLog) -> List[Tuple[dt.datetime, int]]:
    """Step series of in-flight requests [(time, in-flight count after that time)].

    Request +1; done / timeout / reject -1; a gpud restart resets to 0. When the log starts
    mid-stream there are "done lines without a seen request"; the count is clamped at 0.
    """
    # (time, sort key, delta); restarts sort before other events at the same time
    ev: List[Tuple[dt.datetime, int, int]] = []
    ev += [(r.t, 1, +1) for r in log.requests]
    ev += [(t, 1, -1) for t in log.ends + log.timeouts + log.other_ends]
    ev += [(t, 0, 0) for t in log.restarts]
    ev.sort(key=lambda x: (x[0], x[1]))
    out, n = [], 0
    for t, key, d in ev:
        n = 0 if key == 0 else max(0, n + d)
        out.append((t, n))
    return out


def max_in_flight(series: Sequence[Tuple[dt.datetime, int]], lo: dt.datetime,
                  hi: dt.datetime) -> int:
    """Max in-flight count within [lo, hi) (including the count carried into the window)."""
    times = [t for t, _ in series]
    i = bisect.bisect_left(times, lo)
    best = series[i - 1][1] if i > 0 else 0
    for t, n in series[i:]:
        if t >= hi:
            break
        best = max(best, n)
    return best


@dataclasses.dataclass
class WindowStats:
    lo: dt.datetime
    hi: dt.datetime
    grants: int
    host_grants: int
    requests: int
    timeouts: int            # gpud lease timeouts + broker exceptions
    wait_min: List[float]
    occ_min: List[float]
    busy_frac: float         # occupancy seconds / (GPU count x window length)
    max_in_flight: int


def window_stats(log: GpudLog, host: Sequence[Grant], broker_exc: Sequence[dt.datetime],
                 series: Sequence[Tuple[dt.datetime, int]], lo: dt.datetime, hi: dt.datetime,
                 n_gpus: int) -> WindowStats:
    allg = list(log.grants) + list(host)
    sel = [g for g in allg if lo <= g.t_grant < hi]
    span = max(1.0, (hi - lo).total_seconds()) * max(1, n_gpus)
    return WindowStats(
        lo=lo, hi=hi,
        grants=len(sel),
        host_grants=sum(1 for g in sel if g.source == "host"),
        requests=sum(1 for r in log.requests if lo <= r.t < hi)
        + sum(1 for g in host if lo <= g.t_grant - dt.timedelta(seconds=g.wait_s) < hi),
        timeouts=sum(1 for t in list(log.timeouts) + list(broker_exc) if lo <= t < hi),
        wait_min=[g.wait_s / 60 for g in sel],
        occ_min=[g.occ_s / 60 for g in sel],
        busy_frac=busy_seconds(allg, lo, hi) / span,
        max_in_flight=max_in_flight(series, lo, hi),
    )


def bins(start: dt.datetime, end: dt.datetime, width: dt.timedelta) -> List[dt.datetime]:
    out, t = [], start
    while t < end:
        out.append(t)
        t += width
    return out


def _fmt_s(minutes: float) -> str:
    return "-" if minutes != minutes else f"{minutes * 60:.0f}s"   # nan -> "-"


def format_window(w: WindowStats) -> str:
    occ_mean = sum(w.occ_min) / len(w.occ_min) if w.occ_min else float("nan")
    occ_max = max(w.occ_min) if w.occ_min else float("nan")
    wmax = max(w.wait_min) if w.wait_min else float("nan")
    return (f"{w.lo:%m-%d %H:%M}–{w.hi:%m-%d %H:%M}Z"
            f"  grants {w.grants} (host evals {w.host_grants})"
            f"  new requests {w.requests}  lease timeouts {w.timeouts}"
            f"  wait p50/p90/max {_fmt_s(quantile(w.wait_min, .5))}/"
            f"{_fmt_s(quantile(w.wait_min, .9))}/{_fmt_s(wmax)}"
            f"  occupancy mean/max {occ_mean:.1f}/{occ_max:.1f} min"
            f"  busy {w.busy_frac:.0%}  peak in-flight {w.max_in_flight}")


def render(path: pathlib.Path, *, title: str, start: dt.datetime, end: dt.datetime,
           width: dt.timedelta, log: GpudLog, host: Sequence[Grant],
           broker_exc: Sequence[dt.datetime], n_gpus: int, gpu_label: str,
           marks: Sequence[Tuple[dt.datetime, str]] = ()) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt

    edges = bins(start, end, width)
    mids = [e + width / 2 for e in edges]
    series = in_flight_events(log)
    allg = list(log.grants) + list(host)
    per = []
    for e in edges:
        sel = [g for g in allg if e <= g.t_grant < e + width]
        per.append({
            "gpud": sum(1 for g in sel if g.source == "gpud"),
            "host": sum(1 for g in sel if g.source == "host"),
            "req": sum(1 for r in log.requests if e <= r.t < e + width),
            "tmo": sum(1 for t in list(log.timeouts) + list(broker_exc) if e <= t < e + width),
            "wait": [g.wait_s / 60 for g in sel],
            "occ": [g.occ_s / 60 for g in sel],
            "busy": 100 * busy_seconds(allg, e, e + width)
            / (width.total_seconds() * max(1, n_gpus)),
            "inflight": max_in_flight(series, e, e + width),
        })

    plt.rcParams.update({"font.size": 9, "axes.edgecolor": INK2, "axes.labelcolor": INK2,
                         "xtick.color": INK2, "ytick.color": INK2, "text.color": INK})
    fig, axes = plt.subplots(6, 1, figsize=(14, 15), sharex=True, facecolor=SURFACE)
    bw = width.total_seconds() / 86400 * 0.8

    ax = axes[0]
    g_gpud = [p["gpud"] for p in per]
    ax.bar(mids, g_gpud, width=bw, color=BLUE, edgecolor=SURFACE, linewidth=1,
           label="via gpud (selftest / submit precheck / gpu-run)")
    ax.bar(mids, [p["host"] for p in per], bottom=g_gpud, width=bw, color=AQUA,
           edgecolor=SURFACE, linewidth=1, label="host-local lease (seed / official eval)")
    ax.set_title(f"GPU grants per {width.total_seconds() / 60:.0f} min", loc="left", fontsize=10)
    ax.legend(**LEGEND)

    ax = axes[1]
    ax.bar(mids, [p["req"] for p in per], width=bw, color=ORANGE, edgecolor=SURFACE,
           linewidth=1, label="new gpud requests")
    # skip zeros so the baseline isn't a row of crosses
    tmo = [(m, p["tmo"]) for m, p in zip(mids, per) if p["tmo"]]
    ax.plot([m for m, _ in tmo], [n for _, n in tmo], color=RED, linewidth=0, marker="x",
            markersize=6, label="gave up waiting for a GPU (gpud + broker)")
    ax.set_title("New GPU requests (whole gpud) and wait-limit give-ups", loc="left", fontsize=10)
    ax.legend(**LEGEND)

    for ax, key, panel in [(axes[2], "wait", "Queue wait (request -> GPU), minutes"),
                           (axes[3], "occ", "GPU occupancy per request, minutes")]:
        xs = [m for m, p in zip(mids, per) if p[key]]
        vals = [p[key] for p in per if p[key]]
        ax.fill_between(xs, [quantile(v, .1) for v in vals], [quantile(v, .9) for v in vals],
                        color=BLUE, alpha=0.18, linewidth=0, label="p10–p90")
        ax.plot(xs, [quantile(v, .5) for v in vals], color=BLUE, linewidth=2, label="p50")
        ax.scatter(xs, [max(v) for v in vals], s=14, color=BLUE, alpha=0.55, linewidths=0,
                   label="max")
        ax.set_title(panel, loc="left", fontsize=10)
        ax.set_ylabel("minutes")
        ax.legend(**LEGEND)
    axes[2].axhline(CLIENT_WAIT_LIMIT_MIN, color=INK2, linewidth=1, linestyle=(0, (4, 3)))
    axes[2].text(start, CLIENT_WAIT_LIMIT_MIN + 1, " 60 min = client gives up", fontsize=7.5,
                 color=INK2, va="bottom")

    ax = axes[4]
    ax.bar(mids, [p["busy"] for p in per], width=bw, color=BLUE, edgecolor=SURFACE, linewidth=1)
    ax.set_title(f"GPU busy % ({gpu_label}; occupancy / ({n_gpus} GPU x bin))", loc="left",
                 fontsize=10)
    ax.set_ylim(0, 105)

    ax = axes[5]
    ax.step(mids, [p["inflight"] for p in per], where="mid", color=ORANGE, linewidth=1.8)
    ax.set_title("Requests in flight in gpud (waiting + running), max per bin", loc="left",
                 fontsize=10)

    for ax in axes:
        ax.set_facecolor(SURFACE)
        ax.grid(axis="y", color=GRID, linewidth=0.8)
        ax.set_axisbelow(True)
        for s in ("top", "right"):
            ax.spines[s].set_visible(False)
        if ax is not axes[4]:
            ax.set_ylim(bottom=0)
        ax.set_xlim(start, end)
        for t, _ in marks:
            ax.axvline(t, color=INK, linewidth=1.1, linestyle=(0, (2, 2)))
    # Labels go in the first panel, right of each line, cycling 3 heights so neighbors don't overlap
    # (the legend already sits right of the title)
    for i, (t, label) in enumerate(marks):
        if label:
            axes[0].text(t, 0.95 - 0.12 * (i % 3), "  " + label, fontsize=8, va="top",
                         transform=axes[0].get_xaxis_transform())

    hours = (end - start).total_seconds() / 3600
    axes[-1].xaxis.set_major_locator(
        mdates.HourLocator(interval=max(1, round(hours / 12)), tz=UTC))
    axes[-1].xaxis.set_major_formatter(mdates.DateFormatter("%m-%d %H:%M", tz=UTC))
    axes[-1].set_xlabel("time (UTC), bins by grant time")
    fig.suptitle(f"{title} ({start:%m-%d %H:%M}–{end:%m-%d %H:%M} UTC)", x=0.01, ha="left",
                 fontsize=11.5)
    fig.tight_layout(rect=(0, 0, 1, 0.97))
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path)
    plt.close(fig)


def main(argv: Optional[Sequence[str]] = None, now: Optional[dt.datetime] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--log", default="/tmp/hiker-gpud.log",
                    help="gpud log (an archived copy works too)")
    ap.add_argument("--gpu", type=int, default=None,
                    help="count grants on this GPU only (default: all)")
    ap.add_argument("--run", action="append", default=[],
                    help="run directory, repeatable: adds host-local seed / official evals "
                         "and broker errors")
    ap.add_argument("--start", default=None,
                    help="axis start (ISO, UTC); default: launcher.log of --run, "
                         "else the first log event")
    ap.add_argument("--end", default=None, help="axis end (ISO, UTC); default: now")
    ap.add_argument("--bin-min", type=int, default=15, help="bin width (minutes)")
    ap.add_argument("--mark", action="append", default=[],
                    help="vertical marker 'ISO-time=label', repeatable (e.g. pause / resume times)")
    ap.add_argument("--summary-hours", type=float, default=2.0,
                    help="window length (hours) of the stdout summary; "
                         "prints the last window and the one before")
    ap.add_argument("--title", default=None)
    ap.add_argument("--out-dir", default=None,
                    help="PDF output directory; default: first --run directory, "
                         "else the current directory")
    a = ap.parse_args(argv)

    log_path = pathlib.Path(a.log)
    if not log_path.exists():
        print(f"gpud log does not exist: {log_path}", file=sys.stderr)
        return 2
    log = parse_gpud_log(log_path.read_text(errors="ignore").splitlines(), gpu=a.gpu)
    runs = [pathlib.Path(r) for r in a.run]
    host: List[Grant] = []
    bexc: List[dt.datetime] = []
    for r in runs:
        host += host_grants(r, a.gpu)
        bexc += broker_exceptions(r)

    now = now or dt.datetime.now(UTC)
    end = parse_ts(a.end) if a.end else now
    starts = [s for s in (launcher_start(r) for r in runs) if s]
    first = [x for x in ([r.t for r in log.requests[:1]] + [g.t_grant for g in log.grants[:1]]
                         + [g.t_grant for g in host]) if x]
    if a.start:
        start = parse_ts(a.start)
    elif starts:
        start = min(starts)
    elif first:
        start = min(first)
    else:
        print("the log has no request / grant records at all, and no --start was given",
              file=sys.stderr)
        return 2
    if start >= end:
        print(f"start {start:%Y-%m-%dT%H:%M}Z is not earlier than end {end:%Y-%m-%dT%H:%M}Z",
              file=sys.stderr)
        return 2

    if a.gpu is not None:
        n_gpus, gpu_label = 1, f"GPU {a.gpu}"
    elif log.gpus:
        n_gpus, gpu_label = len(log.gpus), "GPUs " + ",".join(map(str, log.gpus))
    else:
        seen = sorted({g.gpu for g in list(log.grants) + host if g.gpu is not None})
        n_gpus, gpu_label = max(1, len(seen)), f"{len(seen)} GPUs seen"

    title = a.title or ((runs[0].name if len(runs) == 1 else "gpud")
                        + " — GPU queue" + (f" on GPU {a.gpu}" if a.gpu is not None else ""))
    out_dir = pathlib.Path(a.out_dir) if a.out_dir else (runs[0] if runs else pathlib.Path.cwd())
    suffix = "" if a.gpu is None else f"_gpu{a.gpu}"
    out = out_dir / f"gpu_queue{suffix}_{now:%y%m%d-%H%M}.pdf"
    render(out, title=title, start=start, end=end, width=dt.timedelta(minutes=a.bin_min),
           log=log, host=host, broker_exc=bexc, n_gpus=n_gpus, gpu_label=gpu_label,
           marks=[parse_mark(m) for m in a.mark])

    series = in_flight_events(log)
    win = dt.timedelta(hours=a.summary_hours)
    print(out)
    for lo in (end - 2 * win, end - win):
        if lo + win > start:
            print("  " + format_window(window_stats(log, host, bexc, series, max(lo, start),
                                                    lo + win, n_gpus)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
