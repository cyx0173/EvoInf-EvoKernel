"""Agent driver abstraction (DESIGN §4.2 / §10.3).

A driver answers exactly one question: given a prompt / cwd / timeout, run one round
and return rc + the output path. Model, effort, base_url and key are all driver
constructor arguments, supplied by the flow section of run.yaml --
**agent configuration is a flow parameter, not a top-level field** (decision 9).
"""

from __future__ import annotations

import abc
import contextlib
import dataclasses
import json
import os
import pathlib
import re
import secrets
import shlex
import subprocess
import time
from typing import Dict, List, Optional


@dataclasses.dataclass
class DriverRun:
    rc: int
    duration_s: float
    output: str
    output_path: str
    timed_out: bool


END_MARK = "### hiker round end rc="


def _end_re(nonce: str) -> "re.Pattern[str]":
    """Exact shape of this turn's sentinel: `<END_MARK><rc> nonce=<per-turn random string>`,
    matched against the whole line.

    Warning: matching only the `END_MARK` prefix is not enough. Observed incident:
    mid-turn, an agent `cat`-ed the previous turn's log, and codex echoed the tool
    output verbatim into the current turn's log, so the old sentinel
    `### hiker round end rc=1` ended up inside this turn's log -- the old `_await`
    matched on the prefix and declared the turn over (apifail) after 550s; the flow
    started the next turn while the first agent process was still alive with nobody
    enforcing its timeout, and two agents ran concurrently in the same workspace for
    30 minutes. The nonce is generated fresh per turn, so neither an agent echoing
    another log nor `ps` printing this turn's command line (where it is the literal
    `$rc`, not a number) can match.
    """
    return re.compile(rf"^{re.escape(END_MARK)}(-?\d+) nonce={re.escape(nonce)}$")


def _read(path: pathlib.Path) -> str:
    try:
        return path.read_text(errors="replace")
    except OSError:
        return ""


class Driver(abc.ABC):
    name = "base"
    # Inside the container the prompt goes via stdin instead (see `_prompt_off_argv`):
    # the prompt in argv is replaced with this value; None = drop that item entirely
    # (claude `-p` without a body reads stdin); codex accepts `-`
    stdin_prompt_arg: Optional[str] = None
    # True = the prompt is **never** in argv and always arrives on stdin, so there is
    # nothing for `_prompt_off_argv` to remove and the host-side path must pipe the
    # prompt file in instead of /dev/null. agy is the only such CLI so far: its `-p`
    # is a value flag that treats a bare `-` as the literal prompt, and its only stdin
    # mode is `--input-format stream-json` (see `AgyDriver`).
    prompt_only_on_stdin: bool = False

    def __init__(self, *, model: str, effort: Optional[str] = None,
                 base_url: Optional[str] = None, api_key_env: str = "",
                 extra_args: Optional[List[str]] = None, **kw):
        self.model = model
        self.effort = effort
        self.base_url = base_url
        self.api_key_env = api_key_env
        self.extra_args = list(extra_args or [])
        self.opts = kw

    @abc.abstractmethod
    def build(self, prompt: str, cwd: pathlib.Path) -> tuple:
        """Return (argv, env_overrides)."""

    # ------------------------------------------------------------ container wrapping
    def _containerize(self, argv: List[str], env_over: Dict[str, str],
                      cwd: pathlib.Path, output_path: pathlib.Path,
                      pid_path: pathlib.Path, nonce: str,
                      stdin_path: Optional[pathlib.Path] = None) -> List[str]:
        """Wrap argv in `docker exec -d` so the agent runs inside the workspace
        container that has **no GPU and no docker.sock** (DESIGN §4.6 security boundary).

        Warning: **`docker exec` on this host neither blocks nor returns output**: it
        returns rc=0 almost immediately while the process inside the container is
        still running. The first version of this code assumed synchronous semantics;
        the result was that every round was judged "zero changes" after 30s, the flow
        declared convergence after three idle rounds -- and meanwhile 32 claude
        processes piled up in the container, still burning tokens. So this is
        **explicitly asynchronous with `-d`**; completion is determined solely by the
        sentinel line the container writes itself (see `_await`). Do not try to infer
        it from rc again.

        Paths are identical on both sides (host /a/b is /a/b in the container too), so
        cwd and absolute paths in the prompt need no translation.
        """
        name = str(self.opts["container"])
        inner = " ".join(shlex.quote(x) for x in argv)
        log, pid = shlex.quote(str(output_path)), shlex.quote(str(pid_path))
        if stdin_path is not None:
            inner += f" < {shlex.quote(str(stdin_path))}"
        flags: List[str] = ["docker", "exec", "-d", "-w", str(cwd)]
        for k, v in env_over.items():
            flags += ["-e", f"{k}={v}"]
        return [*flags, name, "bash", "-lc",
                        f"echo $$ > {pid}; {inner} >> {log} 2>&1; rc=$?; "
                        f"echo \"{END_MARK}$rc nonce={nonce}\" >> {log}"]

    def _prompt_off_argv(self, argv: List[str], prompt: str) -> List[str]:
        """Remove the prompt body from argv; the caller feeds it via stdin instead.

        Warning: a prompt on the command line gets hit by the agent's own `pkill -f`.
        Observed incident: an agent ran `pkill -f 'hiker selftest --quick'` to clean
        up leftover selftests, but the command lines of both the outer `bash -lc` and
        the codex process contained the whole prompt -- which happened to include
        `hiker selftest --quick` -- so it killed itself along with the outer bash, no
        sentinel was written, and the flow waited idly until the turn's 3h timeout.
        With the prompt on stdin, process command lines contain only CLI arguments and
        the prompt file path.
        """
        if self.prompt_only_on_stdin:
            return list(argv)
        out = list(argv)
        i = len(out) - 1 - out[::-1].index(prompt)
        if self.stdin_prompt_arg is None:
            del out[i]
        else:
            out[i] = self.stdin_prompt_arg
        return out

    def stdin_payload(self, prompt: str) -> str:
        """What is actually written to the file that becomes the CLI's stdin.

        claude and codex read the prompt as plain text, so the default is the prompt
        itself. agy only accepts a prompt on stdin as newline-delimited JSON, so it
        wraps it (see `AgyDriver.stdin_payload`). Keeping this separate from the
        prompt means `logs/round-NNN-<agent>.prompt.md` always holds exactly what the
        flow composed -- for agy the file is NDJSON, so the sibling `.prompt.md` is
        written in addition, never instead.
        """
        return prompt

    def _write_stdin(self, prompt: str, output_path: pathlib.Path,
                     prompt_path: pathlib.Path) -> pathlib.Path:
        """Materialise the CLI's stdin next to the round log and return its path.

        When the payload is the prompt verbatim (claude / codex) the prompt file *is*
        the stdin file, so nothing extra is written.
        """
        payload = self.stdin_payload(prompt)
        if payload == prompt:
            return prompt_path
        stdin_path = output_path.with_suffix(".stdin.jsonl")
        stdin_path.write_text(payload)
        return stdin_path

    def _await(self, output_path: pathlib.Path, pid_path: pathlib.Path,
               timeout: float, nonce: str) -> tuple:
        """Wait for the sentinel line to appear; return (rc, timed_out).

        The sentinel solves two problems at once: whether the process in the
        container **has actually finished**, and its exit code -- `docker exec -d`
        provides neither. It also covers the ~200ms container->host visibility delay
        of bind mounts: if the sentinel is visible, all log output before it has
        reached the host too.
        """
        end = _end_re(nonce)
        t0 = time.time()
        while time.time() - t0 < timeout:
            for line in reversed(_read(output_path).splitlines()):
                m = end.match(line)
                if m:
                    return int(m.group(1)), False
            time.sleep(1.0)
        self._kill(pid_path, output_path)
        return 124, True

    def _kill(self, pid_path: pathlib.Path, log_path: pathlib.Path) -> bool:
        """Reap on timeout, and **confirm it is really dead**. Returns whether confirmed.

        What gets killed is the process tree inside the container, not the docker
        client on the host -- that exited long ago, and killing it does nothing to a
        still-running agent (that is exactly how the 32 orphaned claude processes
        happened).

        This uses only the two things verified to be reliable on this host:
        `docker exec -d`, and files on the shared mount. **Do not** switch back to a
        synchronous `docker exec` + `capture_output` to read the result -- it returns
        before the command has really finished, so "killed" would be false while the
        process keeps spending money.
        """
        pid = _read(pid_path).strip()
        if not pid.isdigit():
            return False
        done = log_path.with_suffix(".killed")
        done.unlink(missing_ok=True)
        cmd = (f"pkill -TERM -P {pid}; kill -TERM {pid} 2>/dev/null; sleep 5; "
               f"pkill -KILL -P {pid}; kill -KILL {pid} 2>/dev/null; sleep 1; "
               f"if ps -p {pid} > /dev/null 2>&1; then echo ALIVE > {shlex.quote(str(done))}; "
               f"else echo GONE > {shlex.quote(str(done))}; fi")
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(["docker", "exec", "-d", str(self.opts["container"]),
                            "bash", "-c", cmd], capture_output=True, timeout=60)
        for _ in range(40):
            if "GONE" in _read(done):
                done.unlink(missing_ok=True)
                return True
            if "ALIVE" in _read(done):
                break
            time.sleep(1.0)
        done.unlink(missing_ok=True)
        with contextlib.suppress(OSError), open(log_path, "a") as f:
            f.write(f"\n[driver] ⚠️ after timeout, could not confirm container pid={pid} "
                    f"was killed; it may still be running\n")
        return False

    def run(self, prompt: str, *, cwd: pathlib.Path, timeout: float,
            output_path: pathlib.Path) -> DriverRun:
        argv, env_over = self.build(prompt, cwd)
        # Let `hiker submit/selftest` inside the agent process know who it is --
        # the ledger's agent column depends on it; without it, multi-agent comparison
        # experiments cannot tell who submitted what
        if self.opts.get("name"):
            env_over.setdefault("HIKER_AGENT", str(self.opts["name"]))
        env = dict(os.environ)
        env.update(env_over)
        output_path = pathlib.Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        # The script driver is a zero-cost host-side smoke test and never enters the
        # container, even if agent_defaults carries a container field (the per-run
        # container name is injected by the launcher and applies only to real agents).
        in_container = bool(self.opts.get("container")) and self.name != "script"
        pid_path = output_path.with_suffix(".pid")
        pid_path.unlink(missing_ok=True)
        nonce = secrets.token_hex(8)
        t0 = time.time()
        timed_out = False
        with open(output_path, "w") as f:
            f.write(f"### hiker round: driver={self.name} model={self.model} "
                    f"effort={self.effort} timeout={int(timeout)}s"
                    f"{' container=' + str(self.opts['container']) if in_container else ''}"
                    f" @ {time.strftime('%FT%TZ', time.gmtime())}\n")
            f.flush()
            # the prompt lives under logs/ (outside the workspace, not part of tree_fingerprint)
            prompt_path = output_path.with_suffix(".prompt.md")
            stdin_path: Optional[pathlib.Path] = None
            if in_container or self.prompt_only_on_stdin:
                prompt_path.write_text(prompt)
                stdin_path = self._write_stdin(prompt, output_path, prompt_path)
            if in_container:
                launch = self._containerize(self._prompt_off_argv(argv, prompt), env_over,
                                            cwd, output_path, pid_path, nonce,
                                            stdin_path=stdin_path)
                try:
                    p = subprocess.run(launch, cwd=str(cwd), env=env, capture_output=True,
                                       text=True, timeout=120)
                    rc = 0 if p.returncode == 0 else 127
                    if p.returncode != 0:
                        f.write(f"\n[driver] docker exec launch failed: {p.stderr.strip()[:500]}\n")
                except (OSError, subprocess.SubprocessError) as e:
                    f.write(f"\n[driver] launch failed: {e}\n")
                    rc = 127
            else:
                # A driver whose prompt only travels on stdin would otherwise be handed
                # /dev/null and sit there with an empty turn.
                with contextlib.ExitStack() as stack:
                    stdin_f = (stack.enter_context(open(stdin_path))
                               if stdin_path is not None else subprocess.DEVNULL)
                    try:
                        rc = subprocess.run(
                            argv, cwd=str(cwd), env=env, stdout=f,
                            stderr=subprocess.STDOUT, stdin=stdin_f,
                            timeout=max(30.0, timeout),
                        ).returncode
                    except subprocess.TimeoutExpired:
                        rc, timed_out = 124, True
                    except OSError as e:
                        f.write(f"\n[driver] launch failed: {e}\n")
                        rc = 127
        if in_container and rc == 0:
            rc, timed_out = self._await(output_path, pid_path, timeout, nonce)
        pid_path.unlink(missing_ok=True)
        return DriverRun(rc=rc, duration_s=time.time() - t0, output=_read(output_path),
                         output_path=str(output_path), timed_out=timed_out)


class ClaudeDriver(Driver):
    """Claude Code CLI. base_url points at an Anthropic-protocol endpoint.

    The driver can use DeepSeek and GLM through endpoints that implement
    the /v1/messages API.

    **Why `--output-format stream-json` is always used**: the default `text` mode
    prints the final assistant message in one go **only when the whole turn ends**,
    and writes not a single byte to disk before that. So when a round times out (the
    norm in this repo: `_await` hits the deadline -> `_kill` TERM/KILLs the process
    tree inside the container), the turn never ended, and `round-NNN-<agent>.log`
    contained only the driver's own header line (130 bytes observed) -- not even the
    trailing sentinel line. A claude turn could only be reconstructed afterwards from
    `.agent-home/claude/projects/*/*.jsonl`, while a codex turn was an 80-100KB full
    trajectory; the two drivers' observability was unequal for a long time.
    stream-json is NDJSON: each event is written as a line as it happens, so
    everything before a kill stays in the log.

    Warning: **this switch is paired with `budget.classify()`**: the old apifail
    heuristic was "output contains an API-error keyword **and** the whole text is
    < 2000 bytes"; any single assistant message in an NDJSON stream is far over 2000,
    so it never matched -- hence classify now reads `is_error` / `subtype` from the
    last `type=result` event. Changing only one side would classify failed rounds as
    ok/idle, and the flow would neither back off nor downgrade effort.

    `--include-partial-messages` is not used: it writes every token delta, growing
    logs by an order of magnitude, while what we want is the tool_use trajectory, not
    a token-by-token replay.
    """

    name = "claude"

    def build(self, prompt: str, cwd: pathlib.Path):
        argv = [self.opts.get("bin", os.environ.get("CLAUDE_BIN", "claude"))]
        argv += ["--model", self.model, "--dangerously-skip-permissions"]
        if self.opts.get("stream_json", True):
            # --output-format only takes effect with --print; stream-json also requires --verbose
            argv += ["--output-format", "stream-json", "--verbose"]
        argv += ["-p", prompt]
        if self.effort and self.opts.get("use_effort_flag", True):
            argv += ["--effort", self.effort]
        argv += self.extra_args
        env = {"IS_SANDBOX": "1"}
        if self.base_url:
            env["ANTHROPIC_BASE_URL"] = self.base_url
        key = os.environ.get(self.api_key_env or "ANTHROPIC_AUTH_TOKEN", "")
        if key:
            env["ANTHROPIC_AUTH_TOKEN"] = key
            env["ANTHROPIC_API_KEY"] = key
        return argv, env


class CodexDriver(Driver):
    """Codex CLI (OpenAI protocol).

    Verified against a gateway: both `/v1/responses` (**plural**) and
    `/v1/chat/completions` work; §13.3 settled on responses. codex **ignores the
    `OPENAI_BASE_URL` environment variable** -- a custom endpoint must go through the
    `model_providers` config, injected here via `-c` overrides so we don't have to
    write config.toml into the container (run.yaml is the single source of truth for
    configuration).
    """

    name = "codex"
    stdin_prompt_arg = "-"

    def build(self, prompt: str, cwd: pathlib.Path):
        argv = [self.opts.get("bin", os.environ.get("CODEX_BIN", "codex"))]
        argv += ["exec", "--model", self.model, "--skip-git-repo-check",
                 "--dangerously-bypass-approvals-and-sandbox"]
        if self.base_url:
            wire = self.opts.get("wire_api", "responses")
            argv += ["-c", "model_provider=hiker",
                     "-c", "model_providers.hiker.name=hiker",
                     "-c", f"model_providers.hiker.base_url={self.base_url}",
                     "-c", "model_providers.hiker.env_key=OPENAI_API_KEY",
                     "-c", f"model_providers.hiker.wire_api={wire}"]
        if self.effort:
            argv += ["-c", f"model_reasoning_effort={self.effort}"]
        argv += [*self.extra_args, prompt]
        env = {}
        key = os.environ.get(self.api_key_env or "OPENAI_API_KEY", "")
        if key:
            env["OPENAI_API_KEY"] = key
        return argv, env


class AgyDriver(Driver):
    """Antigravity CLI (`agy`), Google's terminal agent. Gemini-protocol endpoint.

    Three things make it different from the other two drivers, all verified against
    agy 1.5.30 by running the real binary:

    1. **The prompt cannot be a plain stdin stream.** `-p` is a *value* flag: a bare
       `-p` prints help and exits 2, and `-p -` sends the literal string `-` to the
       model. Its only stdin mode is `--input-format stream-json`, which reads one
       NDJSON message per line, so `stdin_payload` wraps the prompt in
       `{"event":"user","message":{"role":"user","content":...}}` (the `event` key is
       required; `type` is rejected with `missing the "event" field`). Hence
       `prompt_only_on_stdin`: there is nothing in argv to strip, and the prompt never
       reaches a process command line, which is the same property the other two
       drivers get from `_prompt_off_argv`.
    2. **A custom endpoint needs both an env var and a settings key.** `GEMINI_API_KEY`
       plus `GOOGLE_GEMINI_BASE_URL` only take effect with `modelProvider: "gemini"`
       in settings.json; `--settings` takes that as an inline JSON object for this
       session only, so nothing has to be written into the container (same reasoning
       as codex's `-c` overrides: run.yaml stays the single source of configuration).
       `settings` in the agent spec is merged over it for anything else.
    3. **Auto-update is pinned off.** agy updates itself in the background; a run that
       silently changed CLI version halfway would not be one experimental condition,
       so `AGY_CLI_DISABLE_AUTO_UPDATE=1` is always set. The image's agy version is
       therefore the version that runs.

    `--output-format stream-json` is used for the same reason as in `ClaudeDriver`:
    NDJSON is written event by event, so a round killed at its timeout still leaves a
    full trajectory on disk. agy's events are keyed `event` (not claude's `type`) and
    end in `{"event":"result","result":{"status":...}}`; `budget.classify` reads both.

    Its config directory is `$HOME/.gemini` and is **not** relocatable (`GEMINI_DIR` /
    `GEMINI_HOME` exist in the binary but do not move it), which is why
    `infra/container.py` mounts the run-private `.agent-home/agy` exactly there.
    """

    name = "agy"
    prompt_only_on_stdin = True

    def build(self, prompt: str, cwd: pathlib.Path):
        argv = [self.opts.get("bin", os.environ.get("AGY_BIN", "agy"))]
        argv += ["--model", self.model, "--dangerously-skip-permissions"]
        argv += ["--input-format", "stream-json", "--output-format", "stream-json"]
        if self.effort:
            argv += ["--effort", self.effort]
        key = os.environ.get(self.api_key_env or "GEMINI_API_KEY", "")
        settings: Dict[str, object] = {}
        if key:
            # Without this agy wants a browser sign-in and ignores the key entirely.
            settings["modelProvider"] = "gemini"
        settings.update(self.opts.get("settings") or {})
        if settings:
            argv += ["--settings", json.dumps(settings, sort_keys=True)]
        argv += self.extra_args
        env = {"AGY_CLI_DISABLE_AUTO_UPDATE": "1"}
        if self.base_url:
            env["GOOGLE_GEMINI_BASE_URL"] = self.base_url
        if key:
            env["GEMINI_API_KEY"] = key
        return argv, env

    def stdin_payload(self, prompt: str) -> str:
        return json.dumps({"event": "user",
                           "message": {"role": "user", "content": prompt}}) + "\n"


class ScriptDriver(Driver):
    """Fake agent: runs a local script and calls no model.

    It exists because the flow layer needs **deterministic, zero-cost** smoke tests --
    the round loop, budget, git-fingerprint idle detection, backoff, relay hand-off
    and the gate should all be verifiable without burning tokens.
    The script reads this round's prompt from `HIKER_PROMPT_FILE`; cwd is the
    agent's workspace.
    """

    name = "script"

    def build(self, prompt: str, cwd: pathlib.Path):
        script = self.opts.get("script") or "true"
        # the prompt lives **outside** the workspace: otherwise it would enter
        # tree_fingerprint and make idle rounds look like progress
        pf = pathlib.Path(cwd).parent / "logs" / "last_prompt.txt"
        pf.parent.mkdir(parents=True, exist_ok=True)
        pf.write_text(prompt)
        return ["bash", "-c", script], {
            "HIKER_PROMPT_FILE": str(pf),
            "HIKER_MODEL": self.model,
        }


DRIVERS: Dict[str, type] = {
    "claude": ClaudeDriver, "codex": CodexDriver, "agy": AgyDriver,
    "script": ScriptDriver,
}


def make(spec: Dict) -> Driver:
    spec = dict(spec)
    kind = spec.pop("driver", "claude")
    if kind not in DRIVERS:
        raise ValueError(f"unknown driver {kind!r}, choices: {sorted(DRIVERS)}")
    return DRIVERS[kind](**spec)
