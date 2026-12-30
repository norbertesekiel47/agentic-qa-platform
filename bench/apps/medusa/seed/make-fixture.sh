#!/bin/sh
# Makes seed/fixture.sql again: upstream's migrations and seed, unchanged, then the
# benchmark's additions, then a dump. Run it only on purpose: Medusa gives every row
# a random ID, so a new dump changes all of them, and the IDs that specs and cases
# target with them (README.md, "Seeded data").
set -eu
cd "$(dirname "$0")"

compose() { docker compose -f compose.yaml "$@"; }
sql() { compose exec -T postgres psql -X -q -v ON_ERROR_STOP=1 -U medusa -d medusa "$@"; }
trap 'compose down -v --remove-orphans --rmi local' EXIT

compose down -v --remove-orphans
compose build backend
compose up -d --wait postgres
compose run --rm backend node_modules/.bin/medusa db:migrate
sql < before-first-start.sql

# The first start fills the search index in the background.
filled="SELECT (SELECT count(*) FROM search_pg_product_v1) = 4
  AND EXISTS (SELECT FROM search_index_version WHERE status = 'ready')
  AND NOT EXISTS (SELECT FROM search_index_sync WHERE status <> 'done')"
compose up -d --wait backend
tries=0
until [ "$(sql -At -c "$filled")" = t ]; do
  tries=$((tries + 1))
  [ "$tries" -lt 120 ] || { echo "the search index didn't fill" >&2; exit 1; }
  sleep 1
done

compose exec -T backend sh -c \
  'cat > temp/after-first-start.js && node_modules/.bin/medusa exec temp/after-first-start.js' \
  < after-first-start.js
compose stop backend

# Two things a dump must not hold: finished workflows, which the backend would delete
# on its own once they expire, and a password hash, which the image build makes.
sql -c 'DELETE FROM workflow_execution' \
  -c "UPDATE provider_identity SET provider_metadata = '{}'"

# pg_dump writes a random key on its \restrict and \unrestrict lines.
compose exec -T postgres pg_dump -U medusa -d medusa --no-owner --no-privileges \
  > fixture.sql.new
sed -e '/^\\restrict /d' -e '/^\\unrestrict /d' fixture.sql.new > fixture.sql
rm fixture.sql.new
