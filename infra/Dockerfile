# hiker images - anyone gets them with `bash infra/build.sh`; no more "create a container,
# then download things by hand".
#
# **One Dockerfile, two variants** (the `WITH_IKET` switch):
#
#   | Variant       | WITH_IKET | CuTe DSL                   | Used for                                    |
#   |---------------|-----------|----------------------------|---------------------------------------------|
#   | hiker-agent:* | 1         | 4.6.3 (with IKET/run-iket) | agent workspace container + plain           |
#   |               |           |                            | `hiker gpu-run` commands                    |
#   | hiker-eval:*  | 0         | base image's 4.4.2 as-is   | selftest / submit / seed / `hiker eval`,    |
#   |               |           | (= official eval stack)    | plus gpu-run commands classified as eval    |
#
#   The two variants are **otherwise identical**: node/claude/codex/agy, hiker runtime deps, the
#   Triton patch (4b), TileLang (4c), runtime user. build.sh builds the tag **from the
#   versions measured inside the image** (e.g.
#   `hiker-eval:cutedsl4.4.2-tilelang0.1.11-triton3.7.0-fb.beta`), never latest - latest is
#   too easily overwritten silently by someone else's build (it happened once, and the
#   overwritten image had lost the Triton patch). The default image names in code are pinned
#   in `gpu_runner/runner.py` as `DEFAULT_AGENT_IMAGE` / `DEFAULT_EVAL_IMAGE`.
#
#   Why split: IKET only ships in CuTe DSL >=4.6 wheels, while the official eval stack pins
#   4.4.2. Profiling needs the former, scoring must use the latter - one image cannot serve
#   both. The cost: CuTe DSL code the agent writes on 4.6.3 may use APIs 4.4.2 lacks;
#   **selftest (eval image) is authoritative**, which is one reason `hiker submit` always
#   runs a selftest first.
#
# Design:
#   * FROM the eval base image: reuse the eval stack (cuda / flashinfer / /venv).
#   * Bake the agent toolchain (node + claude + codex + agy) and hiker runtime deps [all into the
#     image]. They are in the eval variant too (a few hundred MB extra, in exchange for the
#     variants differing by one step and sharing cache).
#   * GitHub / claude.ai were not directly reachable from the original build machines, so
#     everything goes through mirrors: node/claude/codex via npmmirror, PyPI via aliyun.
#     Override the ARGs below to use other sources. agy is the exception: Google ships it
#     only from antigravity.google, which must be reachable (override AGY_INSTALLER to
#     point at a mirror of the bootstrapper).
#
# Build (from the repo root on the host):
#     bash infra/build.sh              # recommended: builds both variants, tags by version
# Requires the base image sol-execbench:latest on the host (eval stack, 30GB, not in the
# repo; it is built from the SOL-ExecBench repo's docker/Dockerfile, and build.sh does that
# for you if it's missing).
#
# hiker itself is [not] installed in the image: it iterates quickly, so the container
# mounts the source read-only at run time and runs it via PYTHONPATH + the
# /usr/local/bin/hiker shim; code changes need no image rebuild.

ARG BASE_IMAGE=sol-execbench:latest
FROM ${BASE_IMAGE}

# The base image's default user depends on the host that built it (the benchmark
# Dockerfile uses HOST_UID=$(id -u)): root if the host was root, otherwise that regular user
# - and as the latter nothing under /usr/local or /root is writable. Install steps always
# switch to root; the runtime user is set at the end of the file from RUNTIME_UID.
USER root

# Pinned versions = reproducible. To upgrade the toolchain, change these, rebuild, and commit separately.
ARG NODE_VERSION=20.20.2
ARG CLAUDE_PKG=@anthropic-ai/claude-code
ARG CODEX_PKG=@openai/codex
ARG NPM_REGISTRY=https://registry.npmmirror.com
ARG NODE_MIRROR=https://cdn.npmmirror.com/binaries/node
ARG PYPI_INDEX=https://mirrors.aliyun.com/pypi/simple/

SHELL ["/bin/bash", "-o", "pipefail", "-c"]

# 1) node - the claude / codex launchers (bin/claude, bin/codex.js) need it.
#    Official release fetched from the npmmirror binary mirror, installed into /usr/local.
RUN curl -fsSL "${NODE_MIRROR}/v${NODE_VERSION}/node-v${NODE_VERSION}-linux-x64.tar.xz" \
      -o /tmp/node.tar.xz \
 && tar -xJf /tmp/node.tar.xz -C /usr/local --strip-components=1 \
 && rm -f /tmp/node.tar.xz \
 && node --version && npm --version

# 2) Global install of the claude + codex CLIs (platform-native binaries come along as optionalDependencies).
RUN npm config set registry "${NPM_REGISTRY}" \
 && npm install -g "${CLAUDE_PKG}" "${CODEX_PKG}" \
 && npm cache clean --force \
 && echo "claude=$(claude --version 2>&1 | head -1)  codex=$(codex --version 2>&1 | head -1)"

# 2b) Antigravity CLI (agy). Not an npm package: a single ~345MB Go binary fetched by
#     Google's bootstrapper, which has no mirror, so this is the one step that needs
#     antigravity.google to be reachable from the build machine.
#     `--dir /usr/local/bin` puts it on PATH for every user; the installer otherwise
#     targets $HOME/.local/bin, which the runtime user may not own.
#     AGY_CLI_DISABLE_AUTO_UPDATE is set as an ENV, not just in the driver: agy
#     self-updates in the background, and a CLI that changes version halfway through a
#     12h run is no longer a single experimental condition. The pinned version is
#     whatever this image was built with - `docker run <image> agy --version` reports it,
#     and it is part of what the image tag stands for.
ARG AGY_INSTALLER=https://antigravity.google/cli/install.sh
RUN curl -fsSL "${AGY_INSTALLER}" -o /tmp/agy-install.sh \
 && bash /tmp/agy-install.sh --dir /usr/local/bin \
 && rm -f /tmp/agy-install.sh \
 && echo "agy=$(AGY_CLI_DISABLE_AUTO_UPDATE=1 agy --version 2>&1 | head -1)"
ENV AGY_CLI_DISABLE_AUTO_UPDATE=1

# 3) hiker runtime deps go into the eval image's own /venv. All of hiker's logic depends
#    only on PyYAML; pyproject.toml / uv.lock are copied in for traceability (the host-side
#    `uv sync` uses the same lock).
COPY pyproject.toml uv.lock /opt/hiker-build/
RUN cd /opt/hiker-build \
 && UV_INDEX_URL="${PYPI_INDEX}" UV_HTTP_TIMEOUT=120 UV_PYTHON_DOWNLOADS=never \
      uv pip install --python /venv/bin/python --no-cache "PyYAML>=6" \
 && /venv/bin/python -c "import yaml; print('PyYAML', yaml.__version__)"

# 4) CuTe DSL: WITH_IKET=1 upgrades to a version with IKET; WITH_IKET=0 leaves the base
#    image's 4.4.2 byte-for-byte untouched.
#    The base image has 4.4.2, whose wheel has **no `iket/` package** (nor does 4.5.2), so
#    the `run-iket` / `CUTE_DSL_COMPILER_OPT=iket` described in `iket-profiling-skill` are
#    simply unavailable. Only from 4.6.3 does `nvidia-cutlass-dsl-libs-base` ship
#    `dsl_packages/iket/` and the console script `run-iket = iket.cli.main:entrypoint`.
#
#    `--no-deps` copies what the base image does: the cu13 variant must be pinned by hand,
#    otherwise the resolver drags in the cu12 libraries too (the benchmark image is CUDA 13,
#    so cu13), and more importantly it must not quietly upgrade numpy / cuda-python / torch
#    in the eval stack. The cost is **completing the dependencies ourselves**: 4.6.x has
#    three new dependencies over 4.4.2, and missing any one means `run-iket` won't import -
#      * `nvidia-cutlass-dsl-libs-core` (new package split out in 4.6; absent in 4.4.2)
#      * `protobuf` (iket traces are perfetto protobuf; majors 5/6/7 all ran that pb2 fine,
#        5.29.6 = the most conservative)
#      * `nvidia-cuda-nvdisasm` (iket uses it to disassemble cubins)
#    numpy 2.2.6 / cuda-python 13.1.1 / typing-extensions 4.15.0 already in the image all
#    satisfy 4.6.3's lower bounds; left alone.
#    The checks at the end of both branches are **deliberate**: a wrong version combination
#    fails the build on the spot, instead of being discovered when some agent calls run-iket
#    mid-run (which is how the missing protobuf was first found). The eval branch conversely
#    asserts there is **no** run-iket and CuTe DSL is still EVAL_CUTLASS_DSL_VERSION, so
#    nobody changes the base image without noticing the eval stack changed with it.
#
#    The ARGs sit right before this step rather than alongside the ones above: in the
#    classic builder a new ARG invalidates the cache of every later layer, so placing them
#    here means a version bump rebuilds only this layer, without re-downloading node/npm.
ARG WITH_IKET=1
ARG CUTLASS_DSL_VERSION=4.6.3
ARG EVAL_CUTLASS_DSL_VERSION=4.4.2
ARG PROTOBUF_VERSION=5.29.6
ARG NVDISASM_VERSION=13.4.92
RUN if [ "${WITH_IKET}" = "1" ]; then \
      UV_INDEX_URL="${PYPI_INDEX}" UV_HTTP_TIMEOUT=300 UV_PYTHON_DOWNLOADS=never \
        uv pip install --python /venv/bin/python --no-cache --no-deps --force-reinstall \
          "nvidia-cutlass-dsl==${CUTLASS_DSL_VERSION}" \
          "nvidia-cutlass-dsl-libs-base==${CUTLASS_DSL_VERSION}" \
          "nvidia-cutlass-dsl-libs-cu13==${CUTLASS_DSL_VERSION}" \
          "nvidia-cutlass-dsl-libs-core==${CUTLASS_DSL_VERSION}" \
          "protobuf==${PROTOBUF_VERSION}" \
          "nvidia-cuda-nvdisasm==${NVDISASM_VERSION}" \
   && /venv/bin/python -c "import importlib.metadata as m, cutlass, iket; v=m.version('nvidia-cutlass-dsl'); print('cutlass-dsl', v, '| iket', iket.__file__); assert v == '${CUTLASS_DSL_VERSION}', v" \
   && run-iket --help > /dev/null \
   && echo "run-iket = $(command -v run-iket)"; \
    elif [ "${WITH_IKET}" = "0" ]; then \
      /venv/bin/python -c "import importlib.metadata as m, cutlass; v=m.version('nvidia-cutlass-dsl'); print('cutlass-dsl', v, '(eval stack, unchanged)'); assert v == '${EVAL_CUTLASS_DSL_VERSION}', v" \
   && ! command -v run-iket; \
    else echo "WITH_IKET must be 0 or 1, got '${WITH_IKET}'" >&2; exit 2; fi

# 4b) Fix Triton: the base image replaces torch's bundled triton 3.5.0 with the
#     `fbtriton==3.7.1` used by the official v1.1 eval stack (benchmark docker/Dockerfile),
#     but that wheel is mis-packaged: `backends/nvidia/driver.py` only looks for the header
#     at `backends/nvidia/launch.h` and the source-tree path
#     `../../../python/triton/runtime/launch.h`, while the wheel installs it at
#     `triton/runtime/launch.h`. So **every** `@triton.jit` kernel and `torch.compile`
#     fails on first launch with `FileNotFoundError: launch.h not found` (in an early smoke
#     run the agent gave up on Triton because of it).
#     Only the header is added; the triton version is not changed - changing it would
#     diverge from the official eval stack.
#     The import self-check at the end only verifies the file is in place (no GPU at build
#     time). See docs/pitfalls.md under Images and toolchains for the original failure.
RUN TD=/venv/lib/python3.12/site-packages/triton \
 && test -f "$TD/runtime/launch.h" \
 && { test -f "$TD/backends/nvidia/launch.h" || cp "$TD/runtime/launch.h" "$TD/backends/nvidia/launch.h"; } \
 && /venv/bin/python -c "import os, triton.backends.nvidia.driver as d; p=[c for c in d._launch_h_candidates if os.path.exists(c)]; assert p, d._launch_h_candidates; print('triton', __import__('triton').__version__, '| launch.h', p[0])"

# 4c) TileLang - **local experiments only**: the official cloud evaluation's
#     SupportedLanguages doesn't include it, so solutions written in it can't be submitted to
#     the leaderboard; local `hiker eval` only checks correctness + timing, regardless of
#     language.
#     The 0.1.11 pin is squeezed out by two constraints:
#       * 0.1.13/0.1.14 require `apache-tvm-ffi>=0.1.11`, while sol_execbench 1.0.2 pins ==0.1.10;
#       * 0.1.12 nominally accepts 0.1.10, but its import actually needs
#         `tvm_ffi.dataclasses.Enum` (absent in 0.1.10), and it depends on `triton` - the
#         resolver would install triton 3.5.0 over fbtriton in the same `triton/` directory,
#         silently replacing the official eval stack's triton (and wiping the 4b patch).
#     `--no-deps` blocks the latter; 0.1.11 is only missing the four deps below, everything
#     else is already in the image at satisfying versions.
ARG TILELANG_VERSION=0.1.11
RUN UV_INDEX_URL="${PYPI_INDEX}" UV_HTTP_TIMEOUT=300 UV_PYTHON_DOWNLOADS=never \
      uv pip install --python /venv/bin/python --no-cache --no-deps \
        "tilelang==${TILELANG_VERSION}" cloudpickle ml-dtypes psutil "z3-solver>=4.13.0,<4.15.5" \
 && /venv/bin/python -c "import tilelang, tvm_ffi, triton, sol_execbench; print('tilelang', tilelang.__version__, '| tvm_ffi', tvm_ffi.__version__, '| triton', triton.__version__); assert tvm_ffi.__version__ == '0.1.10'; assert 'fb' in triton.__version__"

# 5) hiker shim + skip claude onboarding. Runtime HIKER_* / PYTHONPATH / mounts are
#    injected by hiker.infra.container as `docker run` arguments (see that module).
RUN printf '#!/bin/bash\nexec python -m hiker.cli.main "$@"\n' > /usr/local/bin/hiker \
 && chmod +x /usr/local/bin/hiker \
 && printf '{"hasCompletedOnboarding": true}\n' > /root/.claude.json \
 && mkdir -p /root/.claude/skills /root/.codex /root/.cache \
             /root/.gemini/antigravity-cli/skills

# The variant goes into a label: visible at a glance in `docker inspect`, and build.sh uses it to check tag/content consistency.
LABEL org.opencontainers.image.title="hiker-image" \
      org.opencontainers.image.description="hiker image. hiker.with_iket=1: hiker-agent (CuTe DSL 4.6.3 + IKET; agent workspace + gpu-run dev commands). hiker.with_iket=0: hiker-eval (CuTe DSL 4.4.2 = official stack; selftest/submit/seed/eval). Both: Triton launch.h fix + TileLang." \
      hiker.with_iket="${WITH_IKET}"

# Runtime user = host user (build.sh passes $(id -u)/$(id -g); default 0 = root, as before).
# The submit repo / evals / session jsonl the container writes into the run directory must
# be readable and writable by the host-side broker / gate; mismatched uids mean Permission
# denied. container.py mounts both CLIs' homes at /root/.claude and /root/.codex, so even
# when non-root we keep HOME=/root and hand /root over to that user.
ARG RUNTIME_UID=0
ARG RUNTIME_GID=0
RUN if [ "${RUNTIME_UID}" != "0" ]; then \
        chown -R "${RUNTIME_UID}:${RUNTIME_GID}" /root && chmod 755 /root; \
    fi
ENV HOME=/root
USER ${RUNTIME_UID}:${RUNTIME_GID}
