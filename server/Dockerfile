# Collection server for the Copilot shared library.
# Build from the repository root:  docker build -f server/Dockerfile -t copilot-shared .
FROM python:3.12-slim

# The base tag lags Debian security fixes (openssl, zstd): take them at build time.
RUN apt-get update && apt-get upgrade -y && rm -rf /var/lib/apt/lists/*

RUN useradd --system --uid 10001 --home /app copilot \
    && mkdir -p /data && chown copilot /data
WORKDIR /app
COPY server/app.py ./
COPY houdini/scripts/python/houdini_copilot/sharing_schema.py ./

# The commit this image was built from, reported by /api/health.
ARG SOURCE_COMMIT=""
USER copilot
ENV COPILOT_DATA=/data PORT=8080 PYTHONUNBUFFERED=1 BUILD_COMMIT=$SOURCE_COMMIT
VOLUME /data
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --retries=3 CMD \
    python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=4).status == 200 else 1)"
CMD ["python", "app.py"]
