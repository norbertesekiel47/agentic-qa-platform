# Medusa storefront for the benchmark (ADR-0020). Build context: bench/apps/medusa.
FROM node:22.24.0-bookworm-slim@sha256:c88745c2d38bc82ba20d2bdfdb18423b1d2b8968dbcfc6dbae140044ed14b31e
ENV CI=1 NEXT_TELEMETRY_DISABLED=1
RUN corepack enable && corepack prepare pnpm@10.11.1 --activate
WORKDIR /repo

COPY package.json pnpm-lock.yaml pnpm-workspace.yaml .npmrc ./
COPY apps/storefront/package.json apps/storefront/
RUN pnpm install --frozen-lockfile --filter @dtc/storefront

# Stop here if a proprietary package got in (README.md, "Provenance and licenses").
COPY --chmod=0755 docker/no-enterprise-packages.sh /usr/local/bin/no-enterprise-packages
RUN no-enterprise-packages /repo

COPY apps/storefront/ apps/storefront/
WORKDIR /repo/apps/storefront
# next build writes these into the pages and scripts, so changing one needs a new image.
ARG NEXT_PUBLIC_MEDUSA_PUBLISHABLE_KEY NEXT_PUBLIC_MEDUSA_BACKEND_URL
ARG NEXT_PUBLIC_BASE_URL NEXT_PUBLIC_DEFAULT_REGION
ENV NEXT_PUBLIC_MEDUSA_PUBLISHABLE_KEY=$NEXT_PUBLIC_MEDUSA_PUBLISHABLE_KEY \
    NEXT_PUBLIC_MEDUSA_BACKEND_URL=$NEXT_PUBLIC_MEDUSA_BACKEND_URL \
    NEXT_PUBLIC_BASE_URL=$NEXT_PUBLIC_BASE_URL \
    NEXT_PUBLIC_DEFAULT_REGION=$NEXT_PUBLIC_DEFAULT_REGION
# compose.yaml runs the container as node, which may write Next.js's caches and nothing else.
RUN pnpm exec next build && chown -R node:node .next

# BENCH_FLAGS is checked before anything starts (ADR-0022).
COPY --chmod=0755 docker/bench-flags.sh /usr/local/bin/bench-flags

# The server's Date.now() follows the clock Next.js compares it with (ADR-0020).
COPY docker/steady-clock.cjs /usr/local/lib/steady-clock.cjs

ENV NODE_ENV=production NODE_OPTIONS=--require=/usr/local/lib/steady-clock.cjs
EXPOSE 8000
ENTRYPOINT ["bench-flags"]
CMD ["node_modules/.bin/next", "start", "-p", "8000"]
