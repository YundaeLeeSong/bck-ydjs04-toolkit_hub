# [Base image] Python 3.14 slim image matching pyproject.toml requires-python >=3.14
FROM python:3.14-slim

# [System packages] Install ffmpeg for media studio operations and tzdata for IANA timezones
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ffmpeg \
        tzdata \
        ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# [uv package manager] Copy official uv and uvx binaries
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

# [Workspace directory]
WORKDIR /app

# [Dependency layer] Copy project metadata, lockfile, and packaged src/ (including templates and static)
COPY pyproject.toml uv.lock README.md ./
COPY src ./src

# [Install environment] Resolve and install package into isolated virtual environment
RUN uv sync --frozen --no-dev \
    && mkdir -p /var/lib/toolkit-hub /var/cache/toolkit-hub

# [Runtime environment variables] Isolate persistent data and transient cache outside /app source tree
ENV HOST=0.0.0.0 \
    PORT=5000 \
    FLASK_DEBUG=0 \
    TOOLKIT_HUB_DATA_DIR=/var/lib/toolkit-hub \
    TOOLKIT_HUB_CACHE_DIR=/var/cache/toolkit-hub \
    PYTHONUNBUFFERED=1

EXPOSE 5000

# [Default entrypoint] Start Toolkit Hub via uv
CMD ["uv", "run", "toolkit-hub"]
