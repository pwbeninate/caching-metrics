# Content Caching Metrics service on the public Python slim image.
FROM python:3.14-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_ROOT_USER_ACTION=ignore \
    CACHING_DB=/data/metrics.db

# Dependencies first, so code changes don't reinstall them. Tests and their tools stay out.
COPY requirements-runtime.txt /tmp/
RUN pip install -r /tmp/requirements-runtime.txt && rm /tmp/requirements-runtime.txt

# Non-root user. /data is created and chowned before VOLUME, so an empty named volume starts out owned by it.
RUN groupadd --gid 10001 app \
 && useradd --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app \
 && mkdir /data && chown app:app /data

WORKDIR /srv
COPY app ./app
COPY serve.py .

USER 10001:10001
VOLUME /data
EXPOSE 8000

# No curl in slim. Uses https when TLS is configured; unverified because 127.0.0.1 isn't in the certificate.
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c 'import os, ssl, urllib.request; s = "https" if os.environ.get("CACHING_TLS_CERT") else "http"; p = os.environ.get("CACHING_PORT", "8000"); urllib.request.urlopen(s + "://127.0.0.1:" + p + "/healthz", timeout=4, context=ssl._create_unverified_context())'

CMD ["python", "serve.py"]
