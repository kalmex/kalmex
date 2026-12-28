FROM node:24.4.1-bookworm-slim@sha256:36ae19f59c91f3303c7a648f07493fe14c4bd91320ac8d898416327bacf1bbfa AS build
WORKDIR /app
COPY packages/kalmex-ui ./packages/kalmex-ui
COPY frontend ./frontend
COPY LICENSE NOTICE THIRD-PARTY-LICENSES VERSION ./
RUN npm ci --ignore-scripts --no-audit --no-fund --prefix frontend
RUN npm run build --prefix frontend
FROM nginx:1.28.0-alpine@sha256:30f1c0d78e0ad60901648be663a710bdadf19e4c10ac6782c235200619158284
COPY --from=build /app/frontend/dist /usr/share/nginx/html
# nginx writes its configuration from this file at every start; only KALMEX_ names are filled in
ENV NGINX_ENVSUBST_FILTER=^KALMEX_
COPY deploy/self-host/web.conf /etc/nginx/templates/default.conf.template
