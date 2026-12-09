# Imagen de los contenedores de proyecto. El harness la construye sola y la reconstruye si
# cambia algo de esta carpeta (la etiqueta lleva su hash).
FROM node:24-slim AS node
FROM ghcr.io/astral-sh/uv:latest AS uv

FROM python:3.12-slim
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        build-essential ca-certificates curl git jq postgresql procps redis-server ripgrep socat sqlite3 unzip \
        chromium fonts-liberation fonts-noto-color-emoji \
    && rm -rf /var/lib/apt/lists/*

COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx
COPY --from=uv /uv /uvx /usr/local/bin/

# Mismo UID/GID que quien ejecuta el harness: los archivos del proyecto siguen siendo suyos.
ARG HOST_UID
ARG HOST_GID
RUN groupadd -o -g "$HOST_GID" sandbox \
    && useradd -o -m -u "$HOST_UID" -g "$HOST_GID" -s /bin/bash sandbox \
    && install -d -o "$HOST_UID" -g "$HOST_GID" /run/factorie

COPY entrypoint.sh /usr/local/bin/factorie-entrypoint
COPY factorie-postgres.sh /usr/local/bin/factorie-postgres
COPY proxy.py /opt/factorie/proxy.py
RUN chmod 755 /usr/local/bin/factorie-entrypoint /usr/local/bin/factorie-postgres && chmod 644 /opt/factorie/proxy.py

ENV HOME=/home/sandbox \
    PATH=/home/sandbox/.local/bin:/home/sandbox/.npm-global/bin:/usr/local/bin:/usr/bin:/bin \
    NPM_CONFIG_PREFIX=/home/sandbox/.npm-global \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1 \
    PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 \
    PLAYWRIGHT_MCP_EXECUTABLE_PATH=/usr/bin/chromium \
    PLAYWRIGHT_MCP_HEADLESS=true \
    PLAYWRIGHT_MCP_SANDBOX=false
USER sandbox
ENTRYPOINT ["factorie-entrypoint"]
CMD ["sleep", "infinity"]
