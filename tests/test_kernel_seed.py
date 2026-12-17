from __future__ import annotations

import json

from hiker.bench.adapters.sol_execbench import kernel_seed

REFERENCE = '''\
import torch


def get_inputs():
    return [torch.randn(4)]


def run(x):
    return x * 2


if __name__ == "__main__":
    print(run(get_inputs()[0]))
'''


def test_derive_kernel_strips_get_inputs_and_main():
    # use the file-path interface
    import pathlib
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        p = pathlib.Path(td) / "reference.py"
        p.write_text(REFERENCE)
        code = kernel_seed.derive_kernel(p)
    body = code.split("\n", 1)[1]  # drop the comment header, which mentions "get_inputs"
    assert "def run" in body
    assert "get_inputs" not in body
    assert "__main__" not in body
    assert code.startswith("# Starting point")


def test_derive_kernel_unparseable_returns_source(tmp_path):
    p = tmp_path / "reference.py"
    p.write_text("def broken(:\n  pass")  # syntax error
    assert kernel_seed.derive_kernel(p) == "def broken(:\n  pass"


def test_write_seed(tmp_path):
    pdir = tmp_path / "prob"
    pdir.mkdir()
    (pdir / "reference.py").write_text(REFERENCE)
    (pdir / "definition.json").write_text(json.dumps({"name": "my_op_def"}))
    submit = tmp_path / "submit"
    kernel_seed.write_seed(pdir, submit, "my_op")
    assert (submit / "kernel.py").exists()
    sol = json.loads((submit / "solution.json").read_text())
    assert sol["name"] == "my_op_agent"
    assert sol["definition"] == "my_op_def"
    assert sol["spec"]["target_hardware"] == ["LOCAL"]
    assert sol["sources"][0]["path"] == "kernel.py"
