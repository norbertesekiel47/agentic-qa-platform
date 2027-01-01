#!/usr/bin/env bash
# Builds one candidate's package of the spike's trial locally (ADR-0008
# amendment, 2026-09-30), from HEAD, so every measurement traces to a commit:
#   - the image aqa-spike-trial:<candidate>, for fargate, lambda or microvm;
#   - for microvm, also the zip Lambda builds its MicroVM image from,
#     build/microvm-<commit>.zip next to this script.
# The build context holds only what the trial installs: the workspace's
# pyproject files, its lock, and the sources of the packages the trial needs,
# with the readme and the licence that their builds read.
#
# Usage: spikes/hosted-chromium/package.sh fargate|lambda|microvm
set -euo pipefail

candidate=${1:-}
case "$candidate" in
  fargate | lambda | microvm) ;;
  *)
    echo "usage: $0 fargate|lambda|microvm" >&2
    exit 2
    ;;
esac

repo=$(git -C "$(dirname "$0")" rev-parse --show-toplevel)
cd "$repo"
paths=(
  pyproject.toml uv.lock .python-version
  packages/core packages/runner/pyproject.toml packages/runner/README.md
  packages/runner/LICENSE packages/runner/src
  packages/cli/pyproject.toml bench/harness/pyproject.toml
  spikes/hosted-chromium/pyproject.toml spikes/hosted-chromium/src
  spikes/hosted-chromium/Dockerfile
)
if [ -n "$(git status --porcelain -- "${paths[@]}")" ]; then
  echo "commit these first: the package is built from HEAD" >&2
  git status --short -- "${paths[@]}" >&2
  exit 1
fi

commit=$(git rev-parse --short=12 HEAD)
# Outside the repository: a copy of the packages' sources under spikes/ would
# count as modules of our own for the type check and the coverage floor.
context=$(mktemp -d)
trap 'rm -rf "$context"' EXIT
git archive HEAD -- "${paths[@]}" | tar -x -C "$context"
mv "$context/spikes/hosted-chromium/Dockerfile" "$context/Dockerfile"

# Lambda accepts only images built without a provenance attestation.
# https://docs.aws.amazon.com/lambda/latest/dg/python-image.html#python-alt-create
docker build --platform linux/arm64 --provenance=false --target "$candidate" \
  --tag "aqa-spike-trial:$candidate" \
  --label "org.opencontainers.image.revision=$commit" "$context"

if [ "$candidate" = microvm ]; then
  mkdir -p spikes/hosted-chromium/build
  zip="$repo/spikes/hosted-chromium/build/microvm-$commit.zip"
  rm -f "$zip"
  # Everything the image was built from, dotfiles included, so the MicroVM's
  # image can't differ from the local one.
  (cd "$context" && shopt -s dotglob && python3 -m zipfile -c "$zip" *)
  echo "$zip"
fi
