from __future__ import annotations

import json
import pathlib
import subprocess

import pytest

from hiker.flow import drivers


def test_make_dispatch_and_unknown():
    d = drivers.make({"driver": "script", "model": "m"})
    assert isinstance(d, drivers.ScriptDriver)
    assert drivers.make({"model": "m"}).name == "claude"  # default
    with pytest.raises(ValueError):
        drivers.make({"driver": "nope", "model": "m"})


def test_claude_build(monkeypatch):
    monkeypatch.setenv("MYKEY", "secret-token")
    d = drivers.ClaudeDriver(model="deepseek-flash", effort="high",
                             base_url="https://api.example", api_key_env="MYKEY")
    argv, env = d.build("do it", pathlib.Path("/tmp"))
    assert "--model" in argv and "deepseek-flash" in argv
    assert "--dangerously-skip-permissions" in argv
    assert argv[argv.index("-p") + 1] == "do it"
    assert argv[argv.index("--effort") + 1] == "high"
    assert env["ANTHROPIC_BASE_URL"] == "https://api.example"
    assert env["ANTHROPIC_AUTH_TOKEN"] == "secret-token"
    assert env["ANTHROPIC_API_KEY"] == "secret-token"
    assert env["IS_SANDBOX"] == "1"


def test_claude_build_no_key_no_effort_flag(monkeypatch):
    monkeypatch.delenv("NOKEY", raising=False)
    d = drivers.ClaudeDriver(model="m", effort="high", api_key_env="NOKEY",
                             use_effort_flag=False)
    argv, env = d.build("p", pathlib.Path("/tmp"))
    assert "--effort" not in argv
    assert "ANTHROPIC_AUTH_TOKEN" not in env


def test_claude_build_streams_json_by_default():
    """The default must be stream-json: text mode prints only once, when the turn
    ends, while rounds in this repo are routinely KILLed at the deadline -- leaving
    only the driver header line in the round log and losing the whole claude turn
    (codex turns keep a full trajectory). Before changing this default, read the
    ClaudeDriver docstring and the paired note in budget.classify."""
    argv, _ = drivers.ClaudeDriver(model="m").build("p", pathlib.Path("/tmp"))
    assert argv[argv.index("--output-format") + 1] == "stream-json"
    # stream-json also requires --verbose, otherwise the CLI refuses
    assert "--verbose" in argv
    # the prompt still follows -p, and --output-format precedes it (only effective with --print)
    assert argv.index("--output-format") < argv.index("-p")
    assert argv[argv.index("-p") + 1] == "p"
    # no per-token deltas: we want the tool_use trajectory, not a replay
    assert "--include-partial-messages" not in argv


def test_claude_build_stream_json_opt_out():
    argv, _ = drivers.ClaudeDriver(model="m", stream_json=False).build(
        "p", pathlib.Path("/tmp"))
    assert "--output-format" not in argv and "--verbose" not in argv


def test_codex_build(monkeypatch):
    monkeypatch.setenv("CODKEY", "k123")
    d = drivers.CodexDriver(model="deepseek-v4-pro", effort="medium",
                            base_url="https://h/v1", api_key_env="CODKEY")
    argv, env = d.build("solve", pathlib.Path("/tmp"))
    assert "exec" in argv and "deepseek-v4-pro" in argv
    assert "model_provider=hiker" in argv
    assert any("base_url=https://h/v1" in x for x in argv)
    assert any("model_reasoning_effort=medium" in x for x in argv)
    assert argv[-1] == "solve"
    assert env["OPENAI_API_KEY"] == "k123"


def test_codex_build_no_base_url():
    d = drivers.CodexDriver(model="deepseek-v4-pro")
    argv, _ = d.build("go", pathlib.Path("/tmp"))
    assert not any("model_provider" in x for x in argv)


def _submit_dir(tmp_path):
    d = tmp_path / "task" / "submit"
    d.mkdir(parents=True)
    return d


def test_script_driver_run_hermetic(tmp_path):
    cwd = _submit_dir(tmp_path)
    out = tmp_path / "logs" / "r.log"
    d = drivers.ScriptDriver(model="M1", name="large_model",
                             script='echo "AGENT=$HIKER_AGENT MODEL=$HIKER_MODEL"')
    run = d.run("my prompt", cwd=cwd, timeout=30, output_path=out)
    assert run.rc == 0
    assert not run.timed_out
    assert "AGENT=large_model" in run.output
    assert "MODEL=M1" in run.output
    # the prompt lives outside the workspace (not part of tree_fingerprint)
    assert (cwd.parent / "logs" / "last_prompt.txt").read_text() == "my prompt"


def test_script_driver_bad_command(tmp_path):
    cwd = _submit_dir(tmp_path)
    out = tmp_path / "logs" / "r.log"
    d = drivers.ScriptDriver(model="M", script="exit 7")
    run = d.run("p", cwd=cwd, timeout=30, output_path=out)
    assert run.rc == 7


def test_containerize_shape(tmp_path):
    d = drivers.ClaudeDriver(model="m", container="cont-1")
    out = tmp_path / "o.log"
    pid = tmp_path / "o.pid"
    argv = d._containerize(["claude", "-p", "hi"], {"K": "V"},
                           pathlib.Path("/work"), out, pid, "abc123")
    assert argv[:5] == ["docker", "exec", "-d", "-w", "/work"]
    assert "cont-1" in argv
    assert argv[-3] == "bash" and argv[-2] == "-lc"
    assert "-e" in argv and "K=V" in argv
    assert f'{drivers.END_MARK}$rc nonce=abc123' in argv[-1]


def test_await_reads_sentinel(tmp_path):
    d = drivers.ClaudeDriver(model="m", container="c")
    out = tmp_path / "o.log"
    pid = tmp_path / "o.pid"
    out.write_text(f"work work\n{drivers.END_MARK}5 nonce=n1\n")
    rc, timed = d._await(out, pid, timeout=5, nonce="n1")
    assert rc == 5 and timed is False


def test_await_ignores_echoed_foreign_sentinel(tmp_path, monkeypatch):
    """An agent echoing another turn's log (or ps printing this turn's command line)
    must never be taken as the end of this turn.

    Reproduces a real incident: the log contains the previous turn's old-format
    sentinel, another turn's new-format sentinel, and this turn's command line as
    printed by ps (literal `$rc`).
    """
    d = drivers.ClaudeDriver(model="m", container="c")
    out = tmp_path / "o.log"
    pid = tmp_path / "o.pid"
    out.write_text(
        "exec\n/bin/bash -lc 'tail round-009-deepseek.log'\n"
        f"{drivers.END_MARK}1\n"
        f"{drivers.END_MARK}0 nonce=other\n"
        f'{drivers.END_MARK}$rc nonce=mine\n'
        "still working\n")
    monkeypatch.setattr(d, "_kill", lambda p, log: True)
    rc, timed = d._await(out, pid, timeout=1.5, nonce="mine")
    assert rc == 124 and timed is True
    with out.open("a") as f:
        f.write(f"{drivers.END_MARK}3 nonce=mine\n")
    rc, timed = d._await(out, pid, timeout=5, nonce="mine")
    assert rc == 3 and timed is False


def test_await_timeout_invokes_kill(tmp_path, monkeypatch):
    d = drivers.ClaudeDriver(model="m", container="c")
    out = tmp_path / "o.log"
    out.write_text("no sentinel yet\n")
    pid = tmp_path / "o.pid"
    killed = {}
    monkeypatch.setattr(d, "_kill", lambda p, log: killed.setdefault("k", True))
    rc, timed = d._await(out, pid, timeout=0.5, nonce="n")
    assert rc == 124 and timed is True
    assert killed["k"]


def test_read_helper(tmp_path):
    p = tmp_path / "x.txt"
    assert drivers._read(p) == ""  # does not exist
    p.write_text("hi")
    assert drivers._read(p) == "hi"


def test_prompt_off_argv_per_driver():
    c = drivers.ClaudeDriver(model="m", effort="max")
    argv, _ = c.build("PROMPT TEXT", pathlib.Path("/w"))
    out = c._prompt_off_argv(argv, "PROMPT TEXT")
    assert "PROMPT TEXT" not in out and "-p" in out and out[out.index("--effort") + 1] == "max"
    x = drivers.CodexDriver(model="m", base_url="https://h/v1")
    argv, _ = x.build("PROMPT TEXT", pathlib.Path("/w"))
    out = x._prompt_off_argv(argv, "PROMPT TEXT")
    assert "PROMPT TEXT" not in out and out[-1] == "-"


def test_container_launch_keeps_prompt_off_cmdline(tmp_path, monkeypatch):
    """The prompt must not appear on container process command lines: an agent's
    `pkill -f <text from the prompt>` would kill itself.

    Reproduces a real incident: the prompt mentioned `hiker selftest --quick`, the
    agent ran `pkill -f 'hiker selftest --quick'`, and the outer bash was killed
    together with codex.
    """
    seen = {}

    def fake_run(launch, **kw):
        seen["launch"] = launch
        return subprocess.CompletedProcess(launch, 0, "", "")

    monkeypatch.setattr(drivers.subprocess, "run", fake_run)
    d = drivers.CodexDriver(model="m", container="c")
    monkeypatch.setattr(d, "_await", lambda *a, **k: (0, False))
    prompt = "run `hiker selftest --quick` as a selftest"
    out = tmp_path / "logs" / "round-001-sol.log"
    d.run(prompt, cwd=tmp_path, timeout=5, output_path=out)
    cmdline = " ".join(seen["launch"])
    assert "hiker selftest" not in cmdline
    pf = out.with_suffix(".prompt.md")
    assert pf.read_text() == prompt
    assert f"< {pf}" in seen["launch"][-1]


# ------------------------------------------------------------------ agy driver ----

def test_agy_build(monkeypatch):
    monkeypatch.setenv("GKEY", "gem-token")
    d = drivers.AgyDriver(model="gemini-4-neon", effort="high",
                          base_url="https://relay.example", api_key_env="GKEY")
    argv, env = d.build("do it", pathlib.Path("/tmp"))
    assert argv[argv.index("--model") + 1] == "gemini-4-neon"
    assert argv[argv.index("--effort") + 1] == "high"
    assert "--dangerously-skip-permissions" in argv
    # stream-json both ways: NDJSON in (the only stdin mode agy has) and NDJSON out
    # (so a round killed at its timeout still leaves a trajectory on disk)
    assert argv[argv.index("--input-format") + 1] == "stream-json"
    assert argv[argv.index("--output-format") + 1] == "stream-json"
    # the prompt must never reach argv: that is what agy's `-p` would do, and a prompt
    # on a command line is what the agent's own `pkill -f` once matched
    assert "do it" not in argv
    assert json.loads(argv[argv.index("--settings") + 1])["modelProvider"] == "gemini"
    assert env["GOOGLE_GEMINI_BASE_URL"] == "https://relay.example"
    assert env["GEMINI_API_KEY"] == "gem-token"
    # a CLI that self-updates mid-run is not one experimental condition
    assert env["AGY_CLI_DISABLE_AUTO_UPDATE"] == "1"


def test_agy_build_without_key_leaves_provider_alone(monkeypatch):
    """No key = the operator means to use an account sign-in; forcing
    modelProvider=gemini there would break that session instead of helping it."""
    monkeypatch.delenv("NOKEY", raising=False)
    d = drivers.AgyDriver(model="m", api_key_env="NOKEY")
    argv, env = d.build("p", pathlib.Path("/tmp"))
    assert "--settings" not in argv
    assert "GEMINI_API_KEY" not in env


def test_agy_settings_override(monkeypatch):
    monkeypatch.setenv("GKEY", "k")
    d = drivers.AgyDriver(model="m", api_key_env="GKEY",
                          settings={"permissions": {"allow": ["command(*)"]}})
    argv, _ = d.build("p", pathlib.Path("/tmp"))
    s = json.loads(argv[argv.index("--settings") + 1])
    assert s["modelProvider"] == "gemini" and s["permissions"]["allow"] == ["command(*)"]


def test_agy_stdin_payload_is_one_ndjson_user_event():
    d = drivers.AgyDriver(model="m")
    line = d.stdin_payload("hello\nworld")
    assert line.endswith("\n") and len(line.strip().splitlines()) == 1
    obj = json.loads(line)
    # `event` is required; agy rejects claude's `type` key outright
    assert obj["event"] == "user"
    assert obj["message"] == {"role": "user", "content": "hello\nworld"}


def test_agy_prompt_off_argv_is_a_noop():
    """The prompt is never in argv, so the claude/codex removal step has nothing to
    find -- without the guard it would raise ValueError on every round."""
    d = drivers.AgyDriver(model="m")
    argv, _ = d.build("p", pathlib.Path("/tmp"))
    assert d._prompt_off_argv(argv, "p") == argv


def test_agy_writes_separate_stdin_file(tmp_path):
    """The round's .prompt.md must stay the prompt the flow composed; agy's NDJSON
    wrapper goes to a sibling file so both are reviewable afterwards."""
    d = drivers.AgyDriver(model="m")
    out = tmp_path / "round-001-a.log"
    pm = out.with_suffix(".prompt.md")
    pm.write_text("the prompt")
    sp = d._write_stdin("the prompt", out, pm)
    assert sp == out.with_suffix(".stdin.jsonl")
    assert json.loads(sp.read_text())["message"]["content"] == "the prompt"
    assert pm.read_text() == "the prompt"


def test_claude_stdin_file_is_the_prompt_file(tmp_path):
    d = drivers.ClaudeDriver(model="m")
    out = tmp_path / "round-001-a.log"
    pm = out.with_suffix(".prompt.md")
    pm.write_text("p")
    assert d._write_stdin("p", out, pm) == pm
    assert not out.with_suffix(".stdin.jsonl").exists()
