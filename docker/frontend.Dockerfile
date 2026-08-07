# syntax=docker/dockerfile:1
#
# EXL Change Intelligence Platform — SPA image.
#
# Two stages: node builds the bundle, nginx serves it. The node toolchain never
# reaches the published image, which drops it from ~1.1GB to a few tens of MB
# and removes the whole npm supply chain from the runtime attack surface.
#
# Build context is the REPOSITORY ROOT (so nginx.conf can be copied):
#
#     docker build -f docker/frontend.Dockerfile -t exl-cip-frontend .
#

# --------------------------------------------------------------------------- #
# Stage 1 — build
# --------------------------------------------------------------------------- #
FROM node:20-alpine AS build

WORKDIR /app

# Manifests first: `npm ci` re-runs only when dependencies actually change, not
# on every source edit. `npm ci` (not `install`) so the lockfile is authoritative.
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci

COPY frontend/ ./

# Relative by default: nginx proxies /api to the backend on the same origin, so
# the bundle carries no hostname and the same image runs in any environment.
ARG VITE_API_BASE_URL=/api
ENV VITE_API_BASE_URL=$VITE_API_BASE_URL

# `npm run build` is `tsc --noEmit && vite build` — a type error fails the image
# build rather than shipping a broken bundle.
RUN npm run build

# --------------------------------------------------------------------------- #
# Stage 2 — serve
# --------------------------------------------------------------------------- #
FROM nginx:1.27-alpine AS runtime

RUN apk add --no-cache curl

COPY docker/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html

# The stock nginx image runs its master as root to bind port 80 and drops to
# `nginx` for workers. Listening on 5173 instead lets the whole process tree run
# unprivileged, and matches the port the docs and vite dev server use, so the
# URL is identical whether you run `npm run dev` or `docker compose up`.
RUN chown -R nginx:nginx /usr/share/nginx/html /var/cache/nginx /var/log/nginx \
 && touch /var/run/nginx.pid && chown nginx:nginx /var/run/nginx.pid

USER nginx

EXPOSE 5173

HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=3 \
    CMD curl --fail --silent http://localhost:5173/ >/dev/null || exit 1

CMD ["nginx", "-g", "daemon off;"]
