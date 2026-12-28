FROM node:22-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run build

FROM nginxinc/nginx-unprivileged:1.27-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
# Allow exactly the inline theme-bootstrap script that the build emitted.
USER root
RUN HASH="$(cat /usr/share/nginx/html/csp-inline-hash.txt)" \
    && sed -i "s|__CSP_INLINE_SCRIPT_HASH__|'${HASH}'|g" /etc/nginx/conf.d/default.conf \
    && rm /usr/share/nginx/html/csp-inline-hash.txt
USER nginx
EXPOSE 8080
HEALTHCHECK --interval=15s --timeout=3s CMD wget -qO- http://127.0.0.1:8080/healthz || exit 1
