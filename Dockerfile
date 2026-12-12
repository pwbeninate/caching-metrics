# Content Caching Metrics service on the public Python slim image.
# Needs a Postgres database (DATABASE_URL); run "alembic upgrade head" before first start.
FROM python:3.14-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_PYTHON_DOWNLOADS=never \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1 \
    PATH=/opt/venv/bin:$PATH

WORKDIR /srv

# Locked runtime dependencies only (no test tools). uv is mounted for this step, not kept in the image.
COPY pyproject.toml uv.lock .python-version ./
RUN --mount=from=ghcr.io/astral-sh/uv:0.13,source=/uv,target=/bin/uv \
    uv sync --frozen --no-dev --no-install-project

RUN groupadd --gid 10001 app \
 && useradd --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app

COPY app ./app
COPY migrations ./migrations
COPY serve.py alembic.ini ./

USER 10001:10001
EXPOSE 8000

# No curl in slim. Uses https when TLS is configured; unverified because 127.0.0.1 isn't in the certificate.
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c 'import os, ssl, urllib.request; s = "https" if os.environ.get("CACHING_TLS_CERT") else "http"; p = os.environ.get("CACHING_PORT", "8000"); urllib.request.urlopen(s + "://127.0.0.1:" + p + "/healthz", timeout=4, context=ssl._create_unverified_context())'

CMD ["python", "serve.py"]
