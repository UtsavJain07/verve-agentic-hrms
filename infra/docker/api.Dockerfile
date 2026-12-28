# syntax=docker/dockerfile:1
# Verve API image: the FastAPI app, the `verve` command line and the database migrations.
# Build from the repository root: docker build -f infra/docker/api.Dockerfile .

ARG PYTHON_VERSION=3.13

FROM ghcr.io/astral-sh/uv:0.13.13 AS uv

FROM python:${PYTHON_VERSION}-slim AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app

# Install third-party dependencies first: this layer is reused until the lock file changes.
COPY pyproject.toml uv.lock .python-version ./
COPY backend/pyproject.toml backend/pyproject.toml
COPY evals/pyproject.toml evals/pyproject.toml
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --package verve --no-install-workspace

# Then the application itself. It stays an editable install, so the CLI finds
# alembic.ini and migrations/ next to its source in /app/backend.
COPY backend backend
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --package verve

FROM python:${PYTHON_VERSION}-slim AS runtime
ARG APP_COMMIT=unknown
# All rights reserved: the image says so itself, whoever builds it (see LICENSE).
LABEL org.opencontainers.image.licenses="LicenseRef-Proprietary"
ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    APP_COMMIT=${APP_COMMIT}
# The app runs from its own environment, so the base image's pip is never used; it goes, with the
# copies of other libraries it bundles, which image scans report.
RUN python -m pip uninstall --yes --quiet pip \
    && groupadd --system --gid 10001 verve \
    && useradd --system --uid 10001 --gid verve --home-dir /app --no-create-home verve
WORKDIR /app
COPY --from=build /app/.venv /app/.venv
COPY --from=build /app/backend /app/backend
# The committed evaluation reports, which the migrate step loads into the Quality pages.
COPY evals/reports /app/evals/reports
COPY LICENSE /app/LICENSE
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=5s --start-period=20s --retries=5 \
    CMD ["python", "-c", "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health/ready', timeout=3).status == 200 else 1)"]
ENTRYPOINT ["verve"]
CMD ["serve"]
