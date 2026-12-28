FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    CELLIN_BACKEND=sqlite \
    CELLIN_DATA_DIR=/data \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app

COPY pyproject.toml uv.lock README.md LICENSE ./
COPY src ./src

RUN python -m pip install --no-cache-dir --only-binary ':all:' uv==0.13.1 \
    && python -m uv sync --frozen --no-dev --no-editable --extra mcp --extra postgresql --extra neo4j \
    && useradd --create-home --uid 10001 cellin \
    && mkdir -p /data \
    && chown -R cellin:cellin /data

USER cellin

ENTRYPOINT ["cellin", "mcp", "serve"]

