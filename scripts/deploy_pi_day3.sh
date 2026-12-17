#!/usr/bin/env bash
# Transfer a reviewed Day 3 commit to a fresh project directory on the confirmed Pi.
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
cd -- "$root"

if [[ $# -lt 1 || $# -gt 3 || ! "$1" =~ ^[a-zA-Z0-9_-]+@[a-zA-Z0-9.-]+$ || ${3:-} != "" && ${3:-} != --native && ${3:-} != --lan && ${3:-} != --c01 && ${3:-} != --c02 ]]; then
    printf 'BLOCKED Usage: %s user@confirmed-host [full-commit-sha [--native|--lan|--c01|--c02]]\n' "$0" >&2
    exit 2
fi
endpoint=$1
revision=${2:-HEAD}
if [[ "$revision" != HEAD && ! "$revision" =~ ^[0-9a-f]{40}$ ]]; then
    printf 'BLOCKED Supply a full commit SHA or omit it to use HEAD.\n' >&2
    exit 2
fi
revision=$(git rev-parse --verify "$revision^{commit}")
if ! git cat-file -e "$revision:src/embedded_video_stabilizer/day3.py"; then
    printf 'BLOCKED Selected commit does not contain the Day 3 toolkit.\n' >&2
    exit 2
fi
paths=(src configs outputs/.gitkeep)
if [[ ${3:-} == --native ]]; then
    if ! git cat-file -e "$revision:scripts/build_pi_day3b.sh"; then
        printf 'BLOCKED Selected commit does not contain the Phase B native build helper.\n' >&2
        exit 2
    fi
    paths+=(native scripts/build_pi_day3b.sh scripts/package_day3b_evidence.py)
fi
if [[ ${3:-} == --lan ]]; then
    git cat-file -e "$revision:scripts/lan_roll_preview.py"
    paths+=(scripts/lan_roll_preview.py)
fi
if [[ ${3:-} == --c01 || ${3:-} == --c02 ]]; then
    git cat-file -e "$revision:scripts/day3c_intrinsics.py"
    git cat-file -e "$revision:scripts/c01_model.py"
    git cat-file -e "$revision:scripts/c01_preview.py"
    paths+=(scripts/day3c_intrinsics.py scripts/c01_model.py scripts/c01_preview.py)
fi
if [[ ${3:-} == --c02 ]]; then
    git cat-file -e "$revision:scripts/day3c_extrinsics.py"
    git cat-file -e "$revision:scripts/c02_rotation.py"
    paths+=(native scripts/day3c_extrinsics.py scripts/c02_rotation.py)
    if git cat-file -e "$revision:scripts/c02_shutter.py" 2>/dev/null; then
        paths+=(scripts/c02_shutter.py)
    fi
fi

connector=(ssh -F /dev/null -o BatchMode=yes -o StrictHostKeyChecking=yes -o ConnectTimeout=6 "$endpoint")
remote=$("${connector[@]}" '
    set -eu
    model=$(tr -d "\000" < /proc/device-tree/model)
    case "$model" in
        "Raspberry Pi 4 Model B"*) ;;
        *) printf "BLOCKED Unexpected device: %s\n" "$model" >&2; exit 2 ;;
    esac
    test "$(uname -m)" = aarch64
    python3 -c "import sys; sys.exit(sys.version_info < (3, 11))"
    base="$HOME/project16-day3"
    mkdir -p "$base"
    mktemp -d "$base/run.XXXXXXXX"
')
if [[ ! "$remote" =~ ^/[a-zA-Z0-9_./-]+/project16-day3/run\.[a-zA-Z0-9]+$ ]]; then
    printf 'BLOCKED Unexpected deployment directory.\n' >&2
    exit 2
fi

git archive --format=tar "$revision" "${paths[@]}" | "${connector[@]}" "
    set -eu
    cd '$remote'
    tar -xf -
    printf '%s\n' '$revision' > outputs/source-revision.txt
"
printf 'PASS Deployment %s to %s:%s\n' "$revision" "$endpoint" "$remote"
printf 'Deployment directory: %s\n' "$remote"
