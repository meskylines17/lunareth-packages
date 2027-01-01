#!/usr/bin/env bash
# Download and verify the unsigned artifact from a successful build-package run.
#
# Usage:
#   scripts/fetch-artifact.sh RUN_ID OUTPUT_DIR
#
# Repository defaults to meskylines17/lunareth-packages and can be overridden
# with LUNARETH_PACKAGES_REPO. Requires an authenticated gh CLI.
set -euo pipefail

if (($# != 2)); then
    echo "usage: $0 RUN_ID OUTPUT_DIR" >&2
    exit 2
fi
RUN_ID=$1
OUT_DIR=$2
REPO=${LUNARETH_PACKAGES_REPO:-meskylines17/lunareth-packages}
SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
REPO_ROOT=$(cd -- "$SCRIPT_DIR/.." && pwd)

artifact=$(gh api "repos/$REPO/actions/runs/$RUN_ID/artifacts" --paginate \
    --jq '.artifacts[] | select(.name | startswith("lunareth-unsigned-")) | .name' | head -n1)
if [[ -z "$artifact" ]]; then
    echo "no lunareth-unsigned-* artifact found for $REPO run $RUN_ID" >&2
    exit 1
fi

rm -rf -- "$OUT_DIR"
mkdir -p -- "$OUT_DIR"
echo "==> downloading $artifact from $REPO run $RUN_ID"
gh run download "$RUN_ID" --repo "$REPO" --name "$artifact" --dir "$OUT_DIR"

# gh extracts the artifact contents; tolerate an extra artifact-name directory.
if [[ ! -f "$OUT_DIR/manifest.json" ]]; then
    nested="$OUT_DIR/$artifact"
    if [[ -f "$nested/manifest.json" ]]; then
        shopt -s dotglob
        mv -- "$nested"/* "$OUT_DIR"/
        rmdir -- "$nested"
    fi
fi
python3 "$SCRIPT_DIR/verify_artifact.py" "$OUT_DIR" --expect-unsigned --repo-root "$REPO_ROOT"
