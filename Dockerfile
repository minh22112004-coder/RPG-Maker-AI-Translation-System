# ---------------------------------------------------------------------------
# Stage 1: Build dependencies (with build tools)
# ---------------------------------------------------------------------------
FROM python:3.11-slim AS builder

WORKDIR /app

# Install system build dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential \
        curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --upgrade pip \
    && pip install --prefix=/install --no-cache-dir -r requirements.txt

# ---------------------------------------------------------------------------
# Stage 2: Runtime image (minimal footprint)
# ---------------------------------------------------------------------------
FROM python:3.11-slim AS runtime

LABEL maintainer="rpg-translator"
LABEL description="RPG Maker AI Translation System"

WORKDIR /app

# Copy installed packages from builder stage
COPY --from=builder /install /usr/local

# Copy application source
COPY . .

# Create non-root user for security
RUN useradd --create-home --shell /bin/bash appuser \
    && mkdir -p logs config \
    && chown -R appuser:appuser /app

USER appuser

# Default command: run translation with settings from /app/config/settings.yaml
ENTRYPOINT ["python", "main.py"]
CMD ["--config", "config/settings.yaml"]
