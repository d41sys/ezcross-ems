# syntax=docker/dockerfile:1
# ── Stage 1: builder ─────────────────────────────────────────────────────────
FROM python:3.12-slim AS builder

WORKDIR /build

# Install build tools for native extensions (asyncpg, bcrypt)
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc libpq-dev \
    && rm -rf /var/lib/apt/lists/*

# Copy dependency specs and local path packages ([tool.uv.sources]), then
# install non-editable into /venv so the venv is self-contained and relocatable
# to the runtime stage. The backend project itself runs from /app source.
COPY backend/pyproject.toml backend/uv.lock ./backend/
COPY packages/ezcross-engine ./packages/ezcross-engine
COPY packages/metalearn/pyproject.toml packages/metalearn/README.md ./packages/metalearn/
COPY packages/metalearn/metalearn ./packages/metalearn/metalearn
# Linux torch resolves to the CPU-only wheel index (pyproject [[tool.uv.index]]
# pytorch-cpu): no GPU in the runtime, and the default PyPI Linux wheels pull
# ~3 GB of CUDA libraries. UV_NO_CACHE keeps wheel downloads out of the layer.
ENV UV_PROJECT_ENVIRONMENT=/venv \
    UV_NO_CACHE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never
RUN pip install --no-cache-dir --upgrade pip uv \
    && cd backend \
    && uv sync --frozen --no-dev --no-install-project --no-editable

# Drop files the runtime never touches (~0.5 GB): package test suites, type
# stubs and Cython sources, torch's C++ headers and build tools, and PySAM's
# ~670 default-config files. The only
# PySAM default MetaLearn loads is Pvwattsv8.default("PVWattsNone")
# (packages/metalearn/metalearn/energy_model.py); keep exactly that file.
RUN sp=/venv/lib/python3.12/site-packages \
    && find "$sp" -depth -type d \( -name tests -o -name test \) -exec rm -rf {} + \
    && find "$sp" -type f \( -name '*.pyi' -o -name '*.pyx' -o -name '*.pxd' -o -name '*.pxi' \) -delete \
    && rm -rf "$sp/torch/include" "$sp/pyarrow/include" \
    && find "$sp/torch/bin" -type f ! -name torch_shm_manager -delete \
    && find "$sp/PySAM/defaults" -type f ! -name pvwattsv8_pvwattsnone.df -delete

# ── Stage 2: runtime ─────────────────────────────────────────────────────────
FROM python:3.12-slim AS runtime

WORKDIR /app

# Runtime system dependencies only
RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq5 \
    && rm -rf /var/lib/apt/lists/*

# Copy installed virtual environment from builder
COPY --from=builder /venv /venv
ENV PATH="/venv/bin:${PATH}"

# Copy application code
COPY backend/alembic/ alembic/
COPY backend/alembic.ini .
COPY backend/app/ app/

# Non-root user for security
RUN addgroup --system digires && adduser --system --ingroup digires digires
USER digires

EXPOSE 8000

# Default: run the API server. Override CMD in the compose file for the Celery worker.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--http", "h11", "--workers", "2"]
