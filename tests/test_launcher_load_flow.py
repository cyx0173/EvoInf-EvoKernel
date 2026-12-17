"""launcher.load_flow accepts nested flow names (flows/ralph_loop_variants/<kind>/).

Hermetic: writes a minimal flow into a tmp dir and points HIKER_ROOT at it; never imports
the real in-repo flows.
"""

from __future__ import annotations

import pytest

from hiker.orchestrator import launcher as L

_FLOW_PY = """
from hiker.flow import Flow


class Tiny(Flow):
    name = "tiny"

    def run(self, task):
        pass
"""


@pytest.fixture
def flows(tmp_path, monkeypatch):
    monkeypatch.setenv("HIKER_ROOT", str(tmp_path))

    def make(rel: str):
        d = tmp_path / "flows" / rel
        d.mkdir(parents=True)
        (d / "flow.py").write_text(_FLOW_PY)
        return d
    return make


def test_load_nested_flow(flows):
    d = flows("ralph_loop_variants/cute-only")
    f = L.load_flow("ralph_loop_variants/cute-only", {})
    assert type(f).__name__ == "Tiny" and f.flow_dir == d
    # the module name is a valid identifier: / and - were both replaced by _
    assert type(f).__module__ == "hiker_flow_ralph_loop_variants_cute_only"


def test_load_flow_dotted_name(flows):
    """A directory name containing . also loads (unreplaced, importlib would treat it as a
    package path)."""
    flows("grp/v1.2")
    assert type(L.load_flow("grp/v1.2", {})).__module__ == "hiker_flow_grp_v1_2"


def test_flow_dir_overrides_name(flows, tmp_path):
    """With flow.dir set only dir is used; name plays no part in locating files."""
    d = flows("elsewhere/copy")
    assert L.load_flow("ralph_loop", {"dir": str(d)}).flow_dir == d


def test_missing_flow_raises(flows):
    flows("ralph_loop_variants/cute-only")
    with pytest.raises(FileNotFoundError):
        L.load_flow("ralph_loop_variants", {})     # a group directory is not itself a flow
