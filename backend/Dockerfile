ARG BASE_IMAGE=python:3.12-slim-bookworm
FROM ${BASE_IMAGE}

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venv UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never \
    PATH=/opt/venv/bin:$PATH
WORKDIR /app
RUN pip install --no-cache-dir uv==0.9.*

# Dependencies change less often than code, so they get their own layer.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project --no-cache

COPY alembic.ini ./
COPY alembic ./alembic
COPY modelpulse ./modelpulse
RUN uv sync --frozen --no-dev --no-editable --no-cache

RUN useradd --uid 10001 --home-dir /app modelpulse \
    && mkdir -p /data/storage /data/demo \
    && chown -R modelpulse /data
USER modelpulse
ENV MODELPULSE_STORAGE_DIR=/data/storage HOME=/tmp NUMBA_CACHE_DIR=/tmp/numba

EXPOSE 8000
CMD ["uvicorn", "modelpulse.asgi:app", "--host", "0.0.0.0", "--port", "8000"]
