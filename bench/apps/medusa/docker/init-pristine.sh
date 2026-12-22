#!/bin/sh
# Builds the pristine cluster in /pristine from the committed dump, while the image
# is built. It holds the store twice: `medusa` is the live database, and
# `medusa_pristine` is the template that POST /test-api/reset copies it from.
set -eu
printf '%s' "$POSTGRES_PASSWORD" > /tmp/pwfile
initdb -D /pristine -U medusa --pwfile=/tmp/pwfile --auth-local=trust --auth-host=scram-sha-256 > /dev/null
rm /tmp/pwfile
echo "host all all all scram-sha-256" >> /pristine/pg_hba.conf
echo "listen_addresses = '*'" >> /pristine/postgresql.conf

pg_ctl -D /pristine -o "-c listen_addresses=''" -w start > /dev/null
sql() { psql -X -q -v ON_ERROR_STOP=1 -U medusa "$@"; }
sql -d postgres -c 'CREATE DATABASE medusa_pristine'
sql -d medusa_pristine -f /tmp/fixture.sql > /dev/null
# The dump holds no password hash. This one comes from MEDUSA_SEED_PASSWORD. \gset
# fails the build when there is no such customer to update.
sql -d medusa_pristine -v hash="$(cat /tmp/password-hash)" <<'SQL'
UPDATE provider_identity SET provider_metadata = jsonb_build_object('password', :'hash')
  WHERE provider = 'emailpass' AND entity_id = 'customer@medusa.test'
  RETURNING id \gset
SQL
sql -d postgres \
  -c 'ALTER DATABASE medusa_pristine WITH IS_TEMPLATE true ALLOW_CONNECTIONS false' \
  -c 'CREATE DATABASE medusa TEMPLATE medusa_pristine'
pg_ctl -D /pristine -m fast -w stop > /dev/null
