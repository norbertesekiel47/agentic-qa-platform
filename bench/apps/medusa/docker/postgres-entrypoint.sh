#!/bin/sh
# Start from the pristine seeded cluster on every container start.
set -eu
cp -a /pristine/. "$PGDATA"
exec docker-entrypoint.sh "$@"
