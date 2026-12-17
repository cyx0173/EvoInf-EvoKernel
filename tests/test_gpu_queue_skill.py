"""Unit tests for `.claude/skills/gpu_queue/gpu_queue.py`.

Hermetic: only synthetic gpud logs / run dirs under tmp_path; never touches gpud, GPUs or docker.
The script is not part of the hiker package, so it is loaded by file path; its coverage is
measured separately (see "Tests" in the skill's SKILL.md).
"""
from __future__ import annotations

import datetime as dt
import importlib.util
import json
import math
import os
import pathlib
import sys

import pytest

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / ".claude/skills/gpu_queue/gpu_queue.py"
_spec = importlib.util.spec_from_file_location("gpu_queue_skill", SCRIPT)
gq = importlib.util.module_from_spec(_spec)
sys.modules["gpu_queue_skill"] = gq     # dataclasses resolve annotations via sys.modules
_spec.loader.exec_module(gq)

UTC = dt.timezone.utc


def T(hms: str, day: int = 27) -> dt.datetime:
    h, m, s = (int(x) for x in hms.split(":"))
    return dt.datetime(2026, 10, day, h, m, s, tzinfo=UTC)


IMG = "image=hiker-eval:x"


def _req(hms: str, purpose: str, cwd: str, cmd: str) -> str:
    return (f"[gpud 2026-10-27T{hms}Z] request policy=LEAST_OCCUPIED timeout=600 "
            f"purpose={purpose} {IMG} cwd={cwd} cmd={cmd} ...")


SUB = "/r/runs/a/tasks/T/submit"
LOG = "\n".join([
    "[gpud 2026-10-27T10:00:00Z] listening on /tmp/hiker-gpu/gpu.sock  backend=docker",
    "[gpud 2026-10-27T10:00:00Z] allowed roots: ['/r/runs']",
    "[gpud 2026-10-27T10:00:00Z] GPU range: 0,1",
    _req("10:01:00", "dev", SUB, "python3"),
    _req("10:02:00", "eval(declared dev, detected as an eval command)",
         "/r/runs/a/tasks/T/evals/.presnap-a", "bash"),
    _req("10:03:00", "dev", SUB, "ncu"),
    "[gpud 2026-10-27T10:05:00Z] done gpu=0 rc=0 180s (queued 60s)",
    "[gpud 2026-10-27T10:06:00Z] done gpu=1 rc=124 120s (queued 120s)",
    "Traceback (most recent call last):",
    '  File "x.py", line 1, in <module>',
    "[gpud 2026-10-27T11:03:00Z] error: TimeoutError('timed out waiting for a GPU lease "
    "(policy=LEAST_OCCUPIED, waited 3600s).')",
    _req("11:10:00", "dev", "/tmp", "x"),
    "[gpud 2026-10-27T11:10:00Z] rejected: cwd is not under an allowed root: /tmp",
    _req("11:20:00", "dev", "/r/runs/a", "y"),
    "[gpud 2026-10-27T11:20:01Z] error: OSError(34, 'Numerical result out of range')",
    _req("11:30:00", "dev", "/r/runs/a", "z"),
    "[gpud 2026-10-27T12:00:00Z] listening on /tmp/hiker-gpu/gpu.sock  backend=docker",
    "[gpud 2026-10-27T12:00:00Z] GPU range: 0",
    "[gpud 2026-10-27T12:10:00Z] done gpu=0 rc=0 30s (queued 0s)",
]) + "\n"


def parsed(gpu=None):
    return gq.parse_gpud_log(LOG.splitlines(), gpu=gpu)


# ---------------------------------------------------------------- parsing ----

def test_parse_ts_accepts_z_naive_and_offset():
    assert gq.parse_ts("2026-10-27T10:00:00Z") == T("10:00:00")
    assert gq.parse_ts("2026-10-27T10:00:00") == T("10:00:00")
    assert gq.parse_ts("2026-10-27T18:00:00+08:00") == T("10:00:00")
    assert gq.parse_ts("2026-10-27T10:00Z") == T("10:00:00")


def test_parse_gpud_log_all_event_kinds():
    log = parsed()
    assert [r.t for r in log.requests] == [T("10:01:00"), T("10:02:00"), T("10:03:00"),
                                           T("11:10:00"), T("11:20:00"), T("11:30:00")]
    r0 = log.requests[0]
    assert (r0.purpose, r0.cwd, r0.cmd) == ("dev", SUB, "python3")
    assert log.requests[1].purpose == "eval(declared"  # kept verbatim, no semantic parsing
    # done line: grant time = done time - occupancy
    g = log.grants[0]
    assert (g.t_grant, g.wait_s, g.occ_s, g.gpu, g.rc, g.source) == \
        (T("10:02:00"), 60.0, 180.0, 0, "0", "gpud")
    assert g.t_end == T("10:05:00")
    assert len(log.grants) == 3 and len(log.ends) == 3
    assert log.timeouts == [T("11:03:00")]
    assert log.other_ends == [T("11:10:00"), T("11:20:01")]   # reject + non-timeout error
    assert log.restarts == [T("10:00:00"), T("12:00:00")]
    assert log.gpus == [0]                                     # GPU range of the latest startup


def test_parse_gpud_log_new_lease_timeout_format():
    # newer daemons: a lease timeout is a done line "gpu=- rc=124 (queued Ns) ...";
    # it counts as a timeout, not a grant
    line = ("[gpud 2026-10-27T11:00:00Z] done gpu=- rc=124 (queued 3600s) timed out "
            "waiting for a GPU lease (policy=LEAST_OCCUPIED, waited 3600s).")
    log = gq.parse_gpud_log([_req("10:00:00", "dev", SUB, "python3"), line])
    assert log.timeouts == [T("11:00:00")]
    assert log.grants == [] and log.ends == []
    assert dict(gq.in_flight_events(log))[T("11:00:00")] == 0   # in-flight still drops to 0


def test_parse_gpud_log_gpu_filter_only_touches_grants():
    log = parsed(gpu=1)
    assert [g.gpu for g in log.grants] == [1]
    assert len(log.ends) == 3          # in-flight needs every done line
    assert len(log.requests) == 6      # request lines carry no GPU id, cannot be filtered


def test_parse_gpud_log_all_gpus_spec_and_odd_gpu_field():
    log = gq.parse_gpud_log(["[gpud 2026-10-27T10:00:00Z] GPU range: all",
                             "[gpud 2026-10-27T10:05:00Z] done gpu=None rc=125 0s (queued 5s)"])
    assert log.gpus is None
    assert log.grants[0].gpu is None


def test_gpu_int():
    assert gq._gpu_int("3") == 3
    assert gq._gpu_int(5) == 5
    assert gq._gpu_int(None) is None
    assert gq._gpu_int("None") is None
    assert gq._gpu_int(True) is None


# ------------------------------------------------------------ run dirs ----

def _write_result(d: pathlib.Path, **meta) -> pathlib.Path:
    d.mkdir(parents=True, exist_ok=True)
    p = d / "result.json"
    p.write_text(json.dumps({"eval_meta": meta}))
    return p


@pytest.fixture
def run_dir(tmp_path):
    run = tmp_path / "runs" / "run-x"
    task = run / "tasks" / "Quant__001_x"
    ev = task / "evals"
    _write_result(ev / "aaaa1111", gpu=0, duration_s=140.0, waited_s=0.3, rc=0)
    _write_result(ev / "bbbb2222-t-0001-x", gpu="0", duration_s=60.0)        # no waited_s
    mt = _write_result(ev / "cccc3333", gpu=1, duration_s=30.0, waited_s=5)  # not in ledger: mtime
    os.utime(mt, (T("12:00:00").timestamp(),) * 2)
    _write_result(ev / "selftest-20261027-1", gpu=0, duration_s=70.0)       # via gpud, skipped
    _write_result(ev / ".presnap-abc-1", gpu=0, duration_s=30.0)            # via gpud, skipped
    _write_result(ev / "nodur", gpu=0)                                      # no duration, skipped
    (ev / "broken").mkdir()
    (ev / "broken" / "result.json").write_text("{not json")
    (task / "ledger").mkdir(parents=True)
    (task / "ledger" / "submissions.csv").write_text(
        "seq,ticket,detail_csv,ts_eval_start,ts_eval_end\n"
        f"0,seed,{ev}/aaaa1111/detail.csv,2026-10-27T10:10:00Z,2026-10-27T10:10:00Z\n"
        f"1,t-0001-x,{ev}/bbbb2222-t-0001-x/detail.csv,2026-10-27T11:00:00Z,2026-10-27T11:01:00Z\n"
        "2,t-0002-y,,,\n"
        f"3,t-0003-z,{ev}/zzz/detail.csv,,not-a-time\n")
    (run / "tasks" / "stray.txt").write_text("not a task directory")
    (run / "launcher.log").write_text(
        "garbage first line\n"
        "[launcher 2026-10-27T09:59:00Z] ==== run start\n"
        "[launcher 2026-10-27T10:00:00Z] GPU range 0\n")
    (run / "broker.log").write_text(
        "[broker 2026-10-27T11:30:00Z] Q t-0002-y commit=1 official eval start\n"
        "[broker 2026-10-27T11:40:00Z] Q t-0002-y broker error:\n"
        "Traceback (most recent call last):\n"
        "[broker 2026-10-27T12:50:00Z] Q t-0004-w done status=error 0/0 score=0.0000 gpu=None"
        " error=evaluator produced no output (rc=124); gpu_run: timed out waiting for a GPU"
        " lease (policy=LEAST_OCCUPIED).\n"
        "[broker 2026-10-27T12:55:00Z] Q t-0005-v done status=error 0/16 score=0.0000 gpu=0"
        " error=evaluator produced no output (rc=1)\n")
    return run


def test_host_grants_reads_official_evals_only(run_dir):
    hg = {round(g.occ_s): g for g in gq.host_grants(run_dir)}
    assert sorted(hg) == [30, 60, 140]
    seed = hg[140]
    assert (seed.t_end, seed.wait_s, seed.gpu, seed.rc, seed.source) == \
        (T("10:10:00"), 0.3, 0, "0", "host")
    assert hg[60].t_end == T("11:01:00") and hg[60].wait_s == 0 and hg[60].gpu == 0
    assert hg[30].t_end == T("12:00:00")      # no ledger match -> result.json mtime


def test_host_grants_gpu_filter_and_missing_ledger(run_dir, tmp_path):
    assert sorted(g.occ_s for g in gq.host_grants(run_dir, gpu=1)) == [30.0]
    (run_dir / "tasks" / "Quant__001_x" / "ledger" / "submissions.csv").unlink()
    assert len(gq.host_grants(run_dir)) == 3
    assert gq.host_grants(tmp_path / "nope") == []


def test_broker_exceptions_and_launcher_start(run_dir, tmp_path):
    # old-format broker error + new-format lease timeout; other status=error (kernel crashed)
    # does not count
    assert gq.broker_exceptions(run_dir) == [T("11:40:00"), T("12:50:00")]
    assert gq.broker_exceptions(tmp_path) == []
    assert gq.launcher_start(run_dir) == T("09:59:00")
    assert gq.launcher_start(tmp_path) is None
    (tmp_path / "launcher.log").write_text("nothing here\n")
    assert gq.launcher_start(tmp_path) is None


def test_broker_exceptions_error_and_exception_wording(tmp_path):
    (tmp_path / "broker.log").write_text(
        "[broker 2026-10-27T11:30:00Z] Q t-0002-y commit=1 official eval start\n"
        "[broker 2026-10-27T11:40:00Z] Q t-0002-y broker error:\n"
        "Traceback (most recent call last):\n"
        "[broker 2026-10-27T11:45:00Z] Q t-0003-u broker exception:\n"
        "[broker 2026-10-27T12:50:00Z] Q t-0004-w done status=error 0/0 score=0.0000 gpu=None"
        " error=evaluator produced no output (rc=124); gpu_run: timed out waiting for a GPU"
        " lease (policy=LEAST_OCCUPIED).\n"
        "[broker 2026-10-27T12:55:00Z] Q t-0005-v done status=error 0/16 score=0.0000 gpu=0"
        " error=evaluator produced no output (rc=1)\n")
    assert gq.broker_exceptions(tmp_path) == [T("11:40:00"), T("11:45:00"), T("12:50:00")]


def test_parse_mark():
    assert gq.parse_mark("2026-10-23T02:32:56Z=paused 8 runs") == \
        (dt.datetime(2026, 10, 23, 2, 32, 56, tzinfo=UTC), "paused 8 runs")
    assert gq.parse_mark("2026-10-23T02:32:56Z") == \
        (dt.datetime(2026, 10, 23, 2, 32, 56, tzinfo=UTC), "")


# ------------------------------------------------------------ stats ----

def test_quantile_nearest_rank():
    assert math.isnan(gq.quantile([], 0.5))
    assert gq.quantile([3, 1, 2], 0.0) == 1
    assert gq.quantile([3, 1, 2], 0.5) == 2
    assert gq.quantile([3, 1, 2], 1.0) == 3       # stays in bounds
    assert gq.quantile(list(range(10)), 0.9) == 9


def test_busy_seconds_clips_to_window():
    g = gq.Grant(T("10:00:00"), 0, 1800, 0, "0", "gpud")       # 10:00–10:30
    assert gq.busy_seconds([g], T("10:15:00"), T("10:45:00")) == 900
    assert gq.busy_seconds([g], T("10:30:00"), T("11:00:00")) == 0
    assert gq.busy_seconds([g, g], T("09:00:00"), T("12:00:00")) == 3600


def test_in_flight_counts_resets_and_never_negative():
    log = parsed()
    s = gq.in_flight_events(log)
    at = dict(s)
    # 10:00 restart resets, then 3 requests in flight -> 1 left after two are done
    assert at[T("10:03:00")] == 3
    assert at[T("10:06:00")] == 1
    assert at[T("11:03:00")] == 0                 # a timeout also ends a request
    assert at[T("12:00:00")] == 0                 # restart resets (11:30 request lost with gpud)
    assert at[T("12:10:00")] == 0                 # done without a seen request: clamped at 0
    assert min(n for _, n in s) == 0


def test_max_in_flight_includes_carry_in():
    s = gq.in_flight_events(parsed())
    assert gq.max_in_flight(s, T("10:00:00"), T("10:30:00")) == 3
    assert gq.max_in_flight(s, T("10:10:00"), T("10:20:00")) == 1      # carry-in
    assert gq.max_in_flight(s, T("11:00:00"), T("11:05:00")) == 1
    assert gq.max_in_flight([], T("10:00:00"), T("11:00:00")) == 0
    assert gq.max_in_flight(s, T("09:00:00"), T("09:30:00")) == 0      # entirely before any event


def test_window_stats_and_format(run_dir):
    log = parsed()
    host = gq.host_grants(run_dir)
    bexc = gq.broker_exceptions(run_dir)
    s = gq.in_flight_events(log)
    w = gq.window_stats(log, host, bexc, s, T("10:00:00"), T("12:00:00"), n_gpus=2)
    # 2 gpud grants (10:02, 10:04) + 3 host evals (10:07:40, 11:00, 11:59:30)
    assert (w.grants, w.host_grants) == (5, 3)
    # 6 gpud requests + 3 host evals whose start time falls in the window
    assert w.requests == 9
    assert w.timeouts == 2                        # gpud TimeoutError + broker error
    assert sorted(w.wait_min) == sorted([1.0, 2.0, 0.3 / 60, 0.0, 5 / 60])
    busy = (180 + 120 + 140 + 60 + 30) / (2 * 7200)
    assert w.busy_frac == pytest.approx(busy)
    assert w.max_in_flight == 3
    text = gq.format_window(w)
    assert "grants 5 (host evals 3)" in text and "lease timeouts 2" in text
    assert "peak in-flight 3" in text and "busy 4%" in text

    empty = gq.window_stats(gq.GpudLog(), [], [], [], T("01:00:00"), T("02:00:00"), n_gpus=0)
    assert (empty.grants, empty.busy_frac, empty.max_in_flight) == (0, 0.0, 0)
    assert "wait p50/p90/max -/-/-" in gq.format_window(empty)


def test_bins():
    assert gq.bins(T("10:00:00"), T("10:40:00"), dt.timedelta(minutes=15)) == \
        [T("10:00:00"), T("10:15:00"), T("10:30:00")]
    assert gq.bins(T("10:00:00"), T("10:00:00"), dt.timedelta(minutes=15)) == []


# ------------------------------------------------------------ CLI ----

NOW = T("13:00:00")


def test_main_single_gpu_run_writes_pdf_into_run_dir(run_dir, tmp_path, capsys):
    log = tmp_path / "gpud.log"
    log.write_text(LOG)
    rc = gq.main(["--log", str(log), "--gpu", "0", "--run", str(run_dir),
                  "--mark", "2026-10-27T11:00:00Z=handoff", "--mark", "2026-10-27T11:30:00Z"],
                 now=NOW)
    assert rc == 0
    pdf = run_dir / "gpu_queue_gpu0_261027-1300.pdf"
    assert pdf.read_bytes().startswith(b"%PDF")
    out = capsys.readouterr().out.splitlines()
    assert out[0] == str(pdf)
    # start 09:59 (launcher.log), end 13:00: both 2h windows intersect [start, end) -> 2 lines
    assert len(out) == 3
    assert out[1].strip().startswith("10-27 09:59–10-27 11:00Z")   # earlier window clipped to start
    assert out[2].strip().startswith("10-27 11:00–10-27 13:00Z")


def test_main_multi_run_batch_mode_counts_gpus_from_log(run_dir, tmp_path, capsys):
    log = tmp_path / "gpud.log"
    log.write_text(LOG.replace("GPU range: 0\n", "GPU range: 0,1\n"))
    out_dir = tmp_path / "out"
    rc = gq.main(["--log", str(log), "--run", str(run_dir), "--run", str(run_dir),
                  "--start", "2026-10-27T10:00:00Z", "--end", "2026-10-27T12:30:00Z",
                  "--bin-min", "30", "--summary-hours", "1", "--title", "batch",
                  "--out-dir", str(out_dir)], now=NOW)
    assert rc == 0
    assert (out_dir / "gpu_queue_261027-1300.pdf").exists()      # no GPU suffix
    assert len(capsys.readouterr().out.splitlines()) == 3


def test_main_defaults_without_run_use_log_start_and_seen_gpus(tmp_path, monkeypatch, capsys):
    log = tmp_path / "gpud.log"
    log.write_text("\n".join(line for line in LOG.splitlines() if "GPU range" not in line))
    monkeypatch.chdir(tmp_path)
    assert gq.main(["--log", str(log), "--end", "2026-10-27T12:30:00Z"], now=NOW) == 0
    assert (tmp_path / "gpu_queue_261027-1300.pdf").exists()


def test_main_summary_skips_window_before_start(tmp_path, capsys):
    log = tmp_path / "gpud.log"
    log.write_text(LOG)
    assert gq.main(["--log", str(log), "--start", "2026-10-27T12:00:00Z",
                    "--out-dir", str(tmp_path)], now=NOW) == 0
    out = capsys.readouterr().out.splitlines()
    assert len(out) == 2                          # earlier window (09:00-11:00) precedes start
    assert out[1].strip().startswith("10-27 12:00–10-27 13:00Z")


def test_main_error_paths(tmp_path, capsys):
    assert gq.main(["--log", str(tmp_path / "missing.log")], now=NOW) == 2
    empty = tmp_path / "empty.log"
    empty.write_text("[gpud 2026-10-27T10:00:00Z] listening on /tmp/x\n")
    assert gq.main(["--log", str(empty)], now=NOW) == 2
    assert gq.main(["--log", str(empty), "--start", "2026-10-27T14:00:00Z"], now=NOW) == 2
    err = capsys.readouterr().err
    assert "does not exist" in err and "no request / grant records" in err
    assert "not earlier than" in err
