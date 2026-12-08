FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PORT=8000
# NOTE: ENV=production is NOT baked into the image.
# config.py._req() raises on missing required env when ENV=production.
# Set it via `fly secrets set ENV=production` AFTER the upstream API
# keys (STRIPE_*, ANTHROPIC_API_KEY, etc.) are also set. Until then
# the app boots in "dev tolerant" mode and any endpoint needing a
# missing key returns 503 at call time — healthz stays green.

WORKDIR /app

# Install deps first so they cache across code changes.
COPY 13.COCKPIT-CLOUD/cloud_backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy app code.
COPY 13.COCKPIT-CLOUD/cloud_backend/ .
COPY 11.ARCHHUB-APP/01.APP/nodelang/openrouter_defaults.py .
# Export only static product labels into the image; desktop engines are build inputs.
RUN --mount=type=bind,source=11.ARCHHUB-APP/01.APP/nodelang,target=/tmp/watch-source/nodelang,ro \
    PYTHONPATH=/tmp/watch-source python watch_grants.py

# Fly.io / Cloud Run / generic container.
EXPOSE 8000

# SQLite file lives on a mounted volume in production.
VOLUME ["/data"]
ENV DATABASE_URL=/data/archhub_cloud.db

# serve.py starts as root only to chown /data, then runs uvicorn as the
# unprivileged archhub user, at --log-level info (exposure audit SEC-3).
RUN groupadd --system --gid 10001 archhub \
    && useradd --system --uid 10001 --gid 10001 --no-create-home --home-dir /data archhub
CMD ["python", "serve.py"]
