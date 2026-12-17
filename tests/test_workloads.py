from __future__ import annotations

import json

import pytest

from hiker.bench.adapters.sol_execbench import workloads as W


def _mk_csv(tmp_path, rows):
    header = ["kernel_name", "workload_index", "workload_axes_json",
              "baseline_latency_ms", "sol_ms"]
    from hiker import util
    util.write_csv(tmp_path / "w.csv", header, rows)
    return tmp_path / "w.csv"


def test_load_ref_rows_filters_and_sorts(tmp_path):
    csv_path = _mk_csv(tmp_path, [
        {"kernel_name": "op_a", "workload_index": 2,
         "workload_axes_json": '{"n": 8, "c": 1}', "baseline_latency_ms": 10, "sol_ms": 2},
        {"kernel_name": "op_a", "workload_index": 0,
         "workload_axes_json": '{"n": 4, "c": 1}', "baseline_latency_ms": 5, "sol_ms": 1},
        {"kernel_name": "other", "workload_index": 0,
         "workload_axes_json": '{"n": 1}', "baseline_latency_ms": 1, "sol_ms": 1},
    ])
    rows = W.load_ref_rows("op_a", csv_path)
    assert [r.workload_index for r in rows] == [0, 2]  # sorted
    assert rows[0].baseline_ms == 5.0 and rows[0].sol_ms == 1.0


def test_load_ref_rows_unknown_kernel(tmp_path):
    csv_path = _mk_csv(tmp_path, [
        {"kernel_name": "op_a", "workload_index": 0,
         "workload_axes_json": "{}", "baseline_latency_ms": 1, "sol_ms": 1}])
    with pytest.raises(W.AlignmentError):
        W.load_ref_rows("ghost", csv_path)


def _rows():
    return [
        W.RefRow(0, {"batch": 4, "seq": 512, "const": 1}, 10.0, 2.0),
        W.RefRow(1, {"batch": 8, "seq": 512, "const": 1}, 20.0, 4.0),
    ]


def test_match_subset_unique():
    r = W.match(_rows(), {"batch": 4})
    assert r.workload_index == 0


def test_match_zero_hits():
    with pytest.raises(W.AlignmentError):
        W.match(_rows(), {"batch": 999})


def test_match_ambiguous():
    with pytest.raises(W.AlignmentError):
        W.match(_rows(), {"seq": 512})  # matches 2 rows


def test_load_workload_file_and_index(tmp_path):
    pdir = tmp_path / "prob"
    pdir.mkdir()
    (pdir / "workload.jsonl").write_text(
        json.dumps({"axes": {"batch": 8}}) + "\n\n" + json.dumps({"axes": {"batch": 4}}) + "\n")
    lines = W.load_workload_file(pdir)
    assert len(lines) == 2
    idx = W.index_workload_lines(pdir, _rows())
    assert idx == [1, 0]  # row 0 batch=8 -> index1; row 1 batch=4 -> index0


def _flat_rows(n=3):
    # mimic L1/016: all axes in both CSV and jsonl are {}, distinguishable only by row order
    return [W.RefRow(workload_index=i, axes={}, baseline_ms=1.0 + i, sol_ms=0.5)
            for i in range(n)]


def test_resolve_lines_positional_fallback_when_axes_ambiguous():
    wl = [{"axes": {}, "uuid": f"u{i}"} for i in range(3)]
    rows = W.resolve_lines(list(reversed(_flat_rows())), wl)  # argument order doesn't matter
    assert [r.workload_index for r in rows] == [0, 1, 2]
    m = W.uuid_map(wl, [0, 1, 2], rows)
    assert {k: v.workload_index for k, v in m.items()} == {"u0": 0, "u1": 1, "u2": 2}
    # subset eval: only the evaluated rows are aligned; the row-order fallback still checks the
    # full table's row count
    sub = W.resolve_lines(_flat_rows(), wl, [2, 0])
    assert [r.workload_index for r in sub] == [2, 0]


def test_resolve_lines_still_strict_when_counts_differ():
    wl = [{"axes": {}} for _ in range(2)]
    with pytest.raises(W.AlignmentError):
        W.resolve_lines(_flat_rows(3), wl)


def test_resolve_lines_unique_hits_unchanged_and_zero_hit_raises():
    assert [r.workload_index for r in
            W.resolve_lines(_rows(), [{"axes": {"batch": 8}}, {"axes": {"batch": 4}}])] == [1, 0]
    with pytest.raises(W.AlignmentError):
        W.resolve_lines(_rows(), [{"axes": {"batch": 99}}, {"axes": {"batch": 4}}])


def test_resolve_lines_rejects_duplicate_mapping():
    with pytest.raises(W.AlignmentError):
        W.resolve_lines(_rows(), [{"axes": {"batch": 8}}, {"axes": {"batch": 8}}])


def test_match_trace_prefers_uuid_then_axes():
    flat = _flat_rows()
    m = {"u1": flat[1]}
    assert W.match_trace(flat, {"workload": {"axes": {}, "uuid": "u1"}}, m) is flat[1]
    with pytest.raises(W.AlignmentError):  # no uuid and ambiguous: still rejected
        W.match_trace(flat, {"workload": {"axes": {}}}, m)
    assert W.match_trace(_rows(), {"workload": {"axes": {"batch": 4}, "uuid": "zz"}},
                         m).workload_index == 0
