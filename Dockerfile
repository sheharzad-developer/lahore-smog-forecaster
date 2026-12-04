# Production image for the FastAPI backend.
#
# Build from the project root (the backend needs files from ml/ too):
#     docker build -t lahore-smog-api .
# Run (settings come from environment variables, never from a baked-in .env):
#     docker run -p 8000:8000 -e DATABASE_URL=... -e OPENAQ_API_KEY=... lahore-smog-api
#
# The trained model is not copied from the build machine: it is downloaded
# from its GitHub Release and checked against its SHA-256 during the build.

FROM python:3.15-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Dependencies first, so code changes don't reinstall them
COPY backend/requirements.txt backend/requirements.txt
RUN pip install -r backend/requirements.txt

# Only what the API needs at run time
COPY ml/src/la_features.py ml/src/la_features.py
COPY ml/models/learning_alliance_v2_metadata.json ml/models/release_manifest.json ml/models/
COPY backend/ backend/

# Download the released model files and verify their checksums (fails the build otherwise)
RUN python backend/fetch_models.py

# Run as an unprivileged user
RUN useradd --create-home --uid 10001 api && chown -R api /app
USER api

WORKDIR /app/backend
EXPOSE 8000

# Liveness check that does not depend on the database
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", \"8000\")}/livez', timeout=4)" || exit 1

# Hosting platforms set PORT; default to 8000 locally
CMD ["sh", "-c", "exec uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]
