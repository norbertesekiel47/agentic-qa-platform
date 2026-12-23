# Postgres with the seeded store, for the benchmark (ADR-0020). Build context: bench/apps/medusa.
FROM node:22.24.0-bookworm-slim@sha256:c88745c2d38bc82ba20d2bdfdb18423b1d2b8968dbcfc6dbae140044ed14b31e AS password
COPY docker/password-hash.js /
ARG MEDUSA_SEED_PASSWORD
RUN node /password-hash.js "$MEDUSA_SEED_PASSWORD" > /password-hash

FROM postgres:17.12-alpine@sha256:84962f84a57fd2e6333de040999ad81cb6497e10bbf428579955fec06c5db325
COPY --from=password /password-hash /tmp/
COPY seed/fixture.sql /tmp/
COPY docker/init-pristine.sh /tmp/
ARG POSTGRES_PASSWORD
RUN mkdir /pristine && chown postgres:postgres /pristine \
 && gosu postgres sh /tmp/init-pristine.sh \
 && rm /tmp/password-hash /tmp/fixture.sql /tmp/init-pristine.sh

# Every start copies the pristine cluster into the data directory (a tmpfs in
# compose.yaml), so recreating the container resets the store. Nothing here has to
# survive a crash, so Postgres doesn't wait for the disk.
COPY --chmod=0755 docker/postgres-entrypoint.sh /usr/local/bin/medusa-postgres
ENTRYPOINT ["medusa-postgres"]
CMD ["postgres", "-c", "fsync=off", "-c", "synchronous_commit=off", "-c", "full_page_writes=off"]
