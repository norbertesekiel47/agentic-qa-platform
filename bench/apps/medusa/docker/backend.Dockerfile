# Medusa backend for the benchmark (ADR-0020). Build context: bench/apps/medusa.
FROM node:22.24.0-bookworm-slim@sha256:c88745c2d38bc82ba20d2bdfdb18423b1d2b8968dbcfc6dbae140044ed14b31e
ENV CI=1 MEDUSA_DISABLE_TELEMETRY=true
RUN corepack enable && corepack prepare pnpm@10.11.1 --activate
WORKDIR /repo

COPY package.json pnpm-lock.yaml pnpm-workspace.yaml .npmrc ./
COPY apps/backend/package.json apps/backend/
RUN pnpm install --frozen-lockfile --filter @dtc/backend

# Stop here if a proprietary package got in (README.md, "Provenance and licenses").
COPY --chmod=0755 docker/no-enterprise-packages.sh /usr/local/bin/no-enterprise-packages
RUN no-enterprise-packages /repo

COPY apps/backend/ apps/backend/
WORKDIR /repo/apps/backend
RUN pnpm exec medusa build \
 && ln -s /repo/apps/backend/node_modules .medusa/server/node_modules

# BENCH_FLAGS is checked before anything starts (ADR-0022).
COPY --chmod=0755 docker/bench-flags.sh /usr/local/bin/bench-flags

WORKDIR /repo/apps/backend/.medusa/server
# compose.yaml runs the container as node, which may write one folder of the app: the seed's
# script runs from it (seed/make-fixture.sh), and MikroORM's cache folder has that name.
RUN mkdir -p temp && chown -R node:node temp
ENV NODE_ENV=production PORT=9000
EXPOSE 9000
ENTRYPOINT ["bench-flags"]
CMD ["node_modules/.bin/medusa", "start"]
