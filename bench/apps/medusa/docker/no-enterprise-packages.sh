#!/bin/sh
# Fails when a node_modules directory under $1 holds one of Medusa's Enterprise
# Edition packages, or their license's text (ADR-0020). Ours, not upstream.
set -eu
packages=$(find "$1" \( \
  -path '*/node_modules/@medusajs/audit' -o \
  -path '*/node_modules/@medusajs/rbac' -o \
  -path '*/node_modules/@medusajs/auth-oidc' \) -print)
# grep exits 1 when nothing matches, and 2 when it couldn't read something.
status=0
texts=$(grep -rlI 'Medusa Enterprise Edition License' "$1") || status=$?
[ "$status" -le 1 ] || exit "$status"
[ -z "$packages$texts" ] && exit 0
echo "Medusa Enterprise Edition packages or license text found:" >&2
printf '%s\n' "$packages" "$texts" >&2
exit 1
