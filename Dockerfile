# Admin web UI (ADR 0012): built once here, served by the gateway at /admin.
# The output is the same on every architecture, so it is built natively: npm can
# hang when the arm64 image runs it under emulation.
FROM --platform=$BUILDPLATFORM node:22-alpine@sha256:2dcba0c1231f6aeb65339ab6c76a46f4c1e5f697de5a48243abdcbf50edbc498 AS admin-ui
WORKDIR /ui
COPY admin-ui/package.json admin-ui/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY admin-ui/ ./
RUN npm run build

FROM python:3.12.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /srv/asg

RUN groupadd --system --gid 10001 asg \
    && useradd --system --uid 10001 --gid asg --home-dir /srv/asg --shell /usr/sbin/nologin asg

LABEL org.opencontainers.image.title="ZEVYX" \
      org.opencontainers.image.licenses="LicenseRef-ZEVYX-1.2" \
      org.opencontainers.image.source="https://github.com/ARYAN-SUJAY-Tech/zevyx" \
      org.opencontainers.image.documentation="https://github.com/ARYAN-SUJAY-Tech/zevyx/blob/main/docs/getting-started.md"
COPY pyproject.toml README.md LICENSE constraints.txt ./
COPY alembic.ini ./alembic.ini
COPY backend ./backend
COPY --from=admin-ui /ui/dist /srv/asg/admin-ui

RUN python -m pip install --upgrade pip==25.3 \
    && python -m pip install --constraint constraints.txt .

USER 10001:10001
EXPOSE 8000

# Graceful drain (WP8.2): on SIGTERM stop accepting connections and give
# in-flight tool calls up to 30 s to finish before the lifespan shuts down.
STOPSIGNAL SIGTERM
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-proxy-headers", "--timeout-graceful-shutdown", "30"]
