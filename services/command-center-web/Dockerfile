FROM node:24.24.0-alpine AS build
# WP-CICD-004: include this build stage in the SBOM so the bundled npm dependencies are listed.
ARG BUILDKIT_SBOM_SCAN_STAGE=true
WORKDIR /app
COPY services/command-center-web/package.json services/command-center-web/package-lock.json ./
RUN npm ci
COPY services/operations-bff/contracts /operations-bff/contracts
COPY services/command-center-web ./
RUN npm run build

FROM nginx:1.30.9-alpine
ENV TZ=UTC
COPY --chmod=0644 services/command-center-web/nginx.conf /etc/nginx/conf.d/default.conf
COPY --chmod=a+rX --from=build /app/dist /usr/share/nginx/html

# WP-SEC-002: nginx runs as its own unprivileged account; it listens on 8080,
# so it needs no capability, and its pid and cache move to writable paths.
RUN sed -i -e 's,^pid .*,pid /tmp/nginx.pid;,' -e '/^user /d' /etc/nginx/nginx.conf \
    && chown -R nginx:nginx /var/cache/nginx
USER 101
