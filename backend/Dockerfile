# syntax=docker/dockerfile:1
# Contexte de build : racine du repo (workspace uv : pyproject.toml + uv.lock à la racine).

# --- Étape 1 : résolution et installation des dépendances avec uv ------------------
FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim AS builder

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0

WORKDIR /app

# Couche dépendances : invalidée uniquement si le lockfile ou les pyproject changent.
COPY pyproject.toml uv.lock ./
COPY backend/pyproject.toml backend/pyproject.toml
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --package race-telemetry-agent --no-install-workspace

# Couche code applicatif.
COPY backend/src backend/src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --package race-telemetry-agent

# --- Étape 2 : image d'exécution, sans uv ni outils de build ----------------------
FROM python:3.13-slim-bookworm AS runtime

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/app/.venv/bin:$PATH"

RUN groupadd --system app && useradd --system --gid app --home-dir /app app

WORKDIR /app
COPY --from=builder --chown=app:app /app /app

USER app
EXPOSE 8000

HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://localhost:8000/health/live', timeout=2).status == 200 else 1)"]

CMD ["uvicorn", "--factory", "race_telemetry_agent.main:create_app", \
     "--host", "0.0.0.0", "--port", "8000"]
