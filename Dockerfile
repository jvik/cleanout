FROM node:24-alpine AS page
WORKDIR /page
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM ghcr.io/astral-sh/uv:python3.14-alpine AS packages
WORKDIR /app
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --compile-bytecode

FROM python:3.14-alpine
WORKDIR /app
COPY --from=packages /app/.venv .venv
COPY backend/cleanout cleanout
# Compiled now, because the root file system can be read-only and the user can be anyone
RUN python -m compileall -q cleanout
COPY --from=page /page/dist static
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER 1000:1000
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --start-interval=1s \
  CMD ["wget", "-q", "-O", "/dev/null", "http://127.0.0.1:8080/healthz"]
CMD ["python", "-m", "cleanout"]
