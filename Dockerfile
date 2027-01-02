FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Create a non-root user to run the FastAPI process safely.
RUN addgroup --system appgroup && adduser --system --ingroup appgroup appuser

COPY pyproject.toml alembic.ini ./
COPY app ./app
COPY alembic ./alembic
COPY scripts ./scripts
COPY data ./data
COPY tests ./tests

# Install runtime and dev dependencies so both the API server and pytest work in Docker.
RUN pip install ".[dev]"

# Prepare writable upload directory owned by appuser.
RUN mkdir -p /app/storage/uploads && chown -R appuser:appgroup /app

USER appuser

EXPOSE 8000

CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8000"]
