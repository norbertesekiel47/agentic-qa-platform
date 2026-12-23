#!/bin/sh
# Benchmark feature flags (ADR-0022): the entrypoint of the backend's and the storefront's
# images. Ours, not upstream. BENCH_FLAGS is empty or a comma-separated list of flag IDs, each
# 4 lowercase letters or digits. Any other value exits 1, so nothing else reaches a page, and
# the two bench-flags.ts helpers may trust what they read.
set -eu
rest=${BENCH_FLAGS:+"$BENCH_FLAGS,"}
while [ -n "$rest" ]; do
  id=${rest%%,*}
  rest=${rest#*,}
  case "$id" in
    [a-z0-9][a-z0-9][a-z0-9][a-z0-9]) ;;
    *)
      echo "BENCH_FLAGS: invalid flag id '$id' (want 4 lowercase letters or digits, separated by commas)" >&2
      exit 1
      ;;
  esac
done
exec "$@"
