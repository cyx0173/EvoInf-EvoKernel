# Building and selecting images

[Running EvoKernel](running.md) covers host setup. Build both variants from the
repository root with `bash infra/build.sh`. They share [one Dockerfile](../infra/Dockerfile).
The workspace image provides profiling tools. The evaluation image keeps the
benchmark's CuTe DSL version so scores use the expected toolchain.

## Which image runs my code?

| Operation | Docker image | CuTe DSL | Network |
|---|---|---|---|
| Agent workspace, one per run | `hiker-agent` | 4.6.3 with IKET | Bridge |
| Development and profiling via `hiker gpu-run` | `hiker-agent` | 4.6.3 with IKET | None |
| Selftest, submit pre-check, seed, official and manual evaluation | `hiker-eval` | 4.4.2 | None |

The host chooses the image. A CuTe DSL API that works in development may be missing
in evaluation. Test with `hiker selftest`. The mandatory snapshot check rejects a
failing submission with rc=6 before it spends quota.

The workspace has no GPU. Each Docker GPU job sees one GPU, the benchmark and
its own task directory. Development jobs run as root with `SYS_ADMIN` for Nsight
Compute and return file ownership to the host user. Evaluation uses the image
user. See [GPU execution](submit_and_gpu.md#25-execution-gpu_runnerrunnerpy).

**Backend selection matters.** The host runner auto-selects `direct` when it finds
`sol-execbench` on PATH. That path runs a host subprocess and skips the GPU job
image. Set `HIKER_EXEC=docker` for both daemon and launcher to require Docker.
The agent workspace for real coding CLIs still runs in its own container.

## Build options

```bash
bash infra/build.sh
```

| Option | Effect |
|---|---|
| `--base-only` | Ensure the benchmark base exists |
| `--no-base` | Use an existing base without building it |
| `--agent-only` | Build just the workspace and development variant |
| `--eval-only` | Build just the evaluation variant |

The [build script](../infra/build.sh) reuses `BASE_IMAGE` (default
`sol-execbench:latest`) if available. Otherwise it builds the benchmark's
`docker/Dockerfile` from `bench_repo/` or `HIKER_BENCH_REPO` using BuildKit.
Install Buildx for its cache mounts. The two EvoKernel variants use the classic builder.
The script passes the builder's UID and GID, so build for the user who owns the runs.
When proxy variables are set, the build uses the host network and proxy build args.

Both variants include Node.js, Claude Code, Codex, Antigravity, a Triton header
fix and TileLang 0.1.11. `WITH_IKET` controls the CuTe DSL switch.
See [toolchain pitfalls](pitfalls.md#4-images-and-toolchains) for dependency details.

## Select the images

The last lines of the build list the tags it produced. Compare those with
[the defaults](../src/hiker/gpu_runner/runner.py). When they differ, put the
actual tags in both shells **before** starting `hiker-gpud` and `hiker run`.

```bash
export HIKER_AGENT_IMAGE='hiker-agent:<built-tag>'
export HIKER_EVAL_IMAGE='hiker-eval:<built-tag>'
export HIKER_EXEC=docker
```

Replace the placeholders with the build output. The old `HIKER_EXEC_IMAGE` is
ignored. After changing images or runner code, let requests finish and restart
the daemon. Its startup output and `launcher.log` show the selected image names.

## CLI versions and rebuilds

On a clean build, npm resolves the unversioned Claude Code and Codex packages
against the configured registry (default `registry.npmmirror.com`). Its `latest`
tag may lag npm upstream. Rebuilding can reuse a cached Docker layer.
The Google installer needs `antigravity.google` access and installs the current
release of `agy`. `AGY_CLI_DISABLE_AUTO_UPDATE=1` disables its background updater.
To use other sources, see `NODE_MIRROR`, `NPM_REGISTRY`, `PYPI_INDEX` and
`AGY_INSTALLER` in the Dockerfile.

The tag records CuTe DSL, IKET when installed, TileLang, Triton and the detected
agy version. **It omits the Claude Code and Codex versions.** For comparisons,
save the actual IDs and versions alongside the run configuration.

```bash
docker image inspect --format '{{.Id}}' "$HIKER_AGENT_IMAGE" "$HIKER_EVAL_IMAGE"
for cli in claude codex agy; do
    docker run --rm --network none --entrypoint "$cli" "$HIKER_AGENT_IMAGE" --version
done
```

Use the tags selected above for the variables even if the defaults match.
A different image with an existing target tag causes the build to stop. Setting
`FORCE=1` allows replacement after backing up the old image as
`<tag>-pre-<timestamp>`. It does **not** invalidate the Docker build cache.
EvoKernel itself loads from the checked-out source, so ordinary Python changes
do not require rebuilding the image.
