# The benchmark's single origin for Medusa (ADR-0020). Build context: bench/apps/medusa.
FROM nginx:1.29-alpine@sha256:5616878291a2eed594aee8db4dade5878cf7edcb475e59193904b198d9b830de
COPY docker/nginx.conf /etc/nginx/conf.d/default.conf
COPY media/*.png /srv/bench-media/
COPY media/flags/ /srv/bench-media/flags/
# compose.yaml runs the container as nginx, which writes its pid file and temporary files here.
RUN chown nginx:nginx /run /var/cache/nginx
