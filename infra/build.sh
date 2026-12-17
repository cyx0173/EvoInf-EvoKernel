#!/usr/bin/env bash
# Rebuild the hiker container images - the one-command entry point for new machines / collaborators.
#
#   bash infra/build.sh                 # build the base image if missing, then the agent + eval variants
#   bash infra/build.sh --agent-only    # only hiker-agent (CuTe DSL 4.6.3 + IKET)
#   bash infra/build.sh --eval-only     # only hiker-eval (CuTe DSL 4.4.2 = official eval stack)
#   bash infra/build.sh --base-only     # only the base image
#   bash infra/build.sh --no-base       # don't touch the base image (it must already exist)
#
# The same infra/Dockerfile produces **two** images via the `WITH_IKET` switch (roles in the Dockerfile header):
#   hiker-agent:<version>  WITH_IKET=1  agent workspace container + plain `hiker gpu-run` commands
#   hiker-eval:<version>   WITH_IKET=0  selftest / submit / seed / `hiker eval`
#
# **Tags are not latest but version strings measured from the built image**, e.g.
#   hiker-agent:cutedsl4.6.3-iket4.6.3-tilelang0.1.11-triton3.7.0-fb.beta-agy1.5.30
#   hiker-eval:cutedsl4.4.2-tilelang0.1.11-triton3.7.0-fb.beta-agy1.5.30
# We build to a temporary tag, run python once to read the versions, then retag, so the tag always matches the content.
# Default image names in code are pinned in src/hiker/gpu_runner/runner.py as DEFAULT_AGENT_IMAGE /
# DEFAULT_EVAL_IMAGE - when the version string changes (any package upgraded) the script reminds you to update them.
#
# **An existing target tag is not overwritten by default** (latest was once silently overwritten by an
# outside build, losing the Triton patch). To really rebuild the same version: FORCE=1; the old image is backed up as <tag>-pre-<time>.
#
# Environment variables:
#   HIKER_BENCH_REPO  benchmark repo path (default: the bench_repo/ submodule). Needed to build the base image.
#   BASE_IMAGE        base image name (default sol-execbench:latest)
#   FORCE             non-empty = allow overwriting an existing tag (old one backed up first)
#
# Note `DOCKER_BUILDKIT=0` for the two hiker variants: on the original build machine BuildKit swallowed build logs and occasionally hung;
# the classic builder's per-layer output shows which step failed (learned the hard way; don't change it).

set -euo pipefail

LAB="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BASE_IMAGE="${BASE_IMAGE:-sol-execbench:latest}"
BENCH_REPO="${HIKER_BENCH_REPO:-$LAB/bench_repo}"

DO_BASE=true
DO_AGENT=true
DO_EVAL=true
for a in "$@"; do
    case "$a" in
        --base-only)  DO_AGENT=false; DO_EVAL=false ;;
        --no-base)    DO_BASE=false ;;
        --agent-only) DO_EVAL=false ;;
        --eval-only)  DO_AGENT=false ;;
        -h|--help)    sed -n '2,33p' "${BASH_SOURCE[0]}"; exit 0 ;;
        *) echo "unknown argument: $a (see --help)" >&2; exit 2 ;;
    esac
done

has_image() { [ -n "$(docker images -q "$1" 2>/dev/null)" ]; }

if $DO_BASE; then
    if has_image "$BASE_IMAGE"; then
        echo "== base image already present, skipping: $BASE_IMAGE"
    else
        echo "== base image missing, building it from the benchmark repo: $BASE_IMAGE (source $BENCH_REPO/docker/Dockerfile)"
        [ -f "$BENCH_REPO/docker/Dockerfile" ] || {
            echo "$BENCH_REPO/docker/Dockerfile not found; point HIKER_BENCH_REPO at the benchmark repo" >&2
            exit 1
        }
        # Equivalent to the benchmark repo's scripts/run_docker.sh --build (that script also
        # does docker run; here we only build). It ships CUDA 13 + torch + flashinfer + CuTe DSL 4.4.2.
        # BuildKit is required here: the benchmark's Dockerfile uses `RUN --mount=type=cache`
        # (the two variants below stay on the classic builder, see the note at the top).
        DOCKER_BUILDKIT=1 docker build \
            -t "$BASE_IMAGE" \
            --build-arg HOST_UID="$(id -u)" \
            --build-arg HOST_GID="$(id -g)" \
            --build-arg HOST_USER="$(whoami)" \
            -f "$BENCH_REPO/docker/Dockerfile" \
            "$BENCH_REPO"
    fi
fi

# When the host needs a proxy to reach the internet (HTTP(S)_PROXY is often 127.0.0.1:<port>),
# a build container on the bridge network neither gets the variable nor can reach the host's
# loopback: use the host network and pass the proxy through instead (the build is short-lived).
# Proxy build-args are predefined by docker and are not written into the image.
NET_ARGS=()
for v in HTTP_PROXY HTTPS_PROXY NO_PROXY http_proxy https_proxy no_proxy; do
    [ -n "${!v:-}" ] && NET_ARGS+=(--build-arg "$v=${!v}")
done
[ ${#NET_ARGS[@]} -gt 0 ] && NET_ARGS+=(--network host)

# Build the tag from versions read inside the image:
# cutedsl<v>[-iket<v>]-tilelang<v>-triton<v>[-agy<v>].
# docker tags only allow [A-Za-z0-9_.-], so the + in triton's "3.7.0+fb.beta" becomes -.
# agy is in the tag because it is **not pinned by a version argument**: Google's
# bootstrapper always installs the current release, so two builds a week apart give
# different agents from identical Dockerfiles. Without it in the tag, "same tag" would
# stop meaning "same agent behaviour" - exactly the property the tag exists for.
version_tag() {
    docker run --rm --entrypoint /venv/bin/python "$1" -c '
import importlib.metadata as m, re, shutil, subprocess, triton
def v(p):
    try:
        return m.version(p)
    except m.PackageNotFoundError:
        return None
parts = ["cutedsl" + v("nvidia-cutlass-dsl")]
if shutil.which("run-iket"):
    parts.append("iket" + v("nvidia-cutlass-dsl-libs-base"))
tl = v("tilelang")
if tl:
    parts.append("tilelang" + tl)
parts.append("triton" + triton.__version__.replace("+", "-"))
if shutil.which("agy"):
    try:
        out = subprocess.run(["agy", "--version"], capture_output=True, text=True,
                             timeout=120).stdout
        got = re.search(r"[0-9]+(?:\.[0-9]+)+", out)
        if got:
            parts.append("agy" + got.group(0))
    except (OSError, subprocess.SubprocessError):
        pass
print("-".join(parts))'
}

build_variant() {   # $1=repo name (hiker-agent|hiker-eval)  $2=WITH_IKET
    local repo="$1" with_iket="$2" tmp final
    tmp="$repo:building-$(date +%y%m%d-%H%M%S)"
    echo "== building $repo (WITH_IKET=$with_iket, FROM $BASE_IMAGE) -> temporary tag $tmp"
    DOCKER_BUILDKIT=0 docker build \
        -f "$LAB/infra/Dockerfile" \
        --build-arg BASE_IMAGE="$BASE_IMAGE" \
        --build-arg WITH_IKET="$with_iket" \
        --build-arg RUNTIME_UID="$(id -u)" \
        --build-arg RUNTIME_GID="$(id -g)" \
        "${NET_ARGS[@]}" \
        -t "$tmp" \
        "$LAB"
    final="$repo:$(version_tag "$tmp")"
    if has_image "$final"; then
        if [ "$(docker images -q "$final")" = "$(docker images -q "$tmp")" ]; then
            echo "== $final is already the same image (full cache hit), leaving it"
            docker rmi "$tmp" > /dev/null
            BUILT+=("$final")
            return
        fi
        if [ -z "${FORCE:-}" ]; then
            echo "!! $final already exists with different content; refusing to overwrite (new image left at $tmp)." >&2
            echo "   To really replace it: FORCE=1 bash infra/build.sh ... (the old one is backed up first)" >&2
            exit 3
        fi
        local bak="$final-pre-$(date +%y%m%d-%H%M%S)"
        docker tag "$final" "$bak"
        echo "== old image backed up as $bak (roll back: docker tag $bak $final)"
    fi
    docker tag "$tmp" "$final"
    docker rmi "$tmp" > /dev/null
    echo "== produced $final"
    BUILT+=("$final")
}

BUILT=()
$DO_AGENT && build_variant hiker-agent 1
$DO_EVAL && build_variant hiker-eval 0

echo "== done"
for img in "${BUILT[@]}"; do echo "   $img"; done
# Compare with the defaults in code: a mismatch is not an error (maybe an upgrade is intended), but remind to update the constants, otherwise the new image will not be used.
if [ ${#BUILT[@]} -gt 0 ]; then
    defaults="$(PYTHONPATH="$LAB/src" python3 -c \
        'from hiker.gpu_runner import runner as r; print(r.DEFAULT_AGENT_IMAGE); print(r.DEFAULT_EVAL_IMAGE)' \
        2>/dev/null || true)"
    for img in "${BUILT[@]}"; do
        grep -qxF "$img" <<< "$defaults" || echo "   WARNING: $img is not a default image in code; to use it, update DEFAULT_*_IMAGE in src/hiker/gpu_runner/runner.py"
    done
fi
