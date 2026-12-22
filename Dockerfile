# ---- Build stage: install dependencies with uv on alpine ----
FROM python:3.15-alpine AS builder

WORKDIR /build

RUN pip install --no-cache-dir uv

COPY pyproject.toml .
RUN uv venv /opt/venv && uv pip install --python /opt/venv --no-cache .

# ---- Runtime stage: clean alpine without build tools ----
FROM python:3.15-alpine

LABEL org.opencontainers.image.source="https://github.com/empul-dev/empulse"
LABEL org.opencontainers.image.description="Activity monitoring for Emby Server"

WORKDIR /app

# The venv path does not contain the Python version, so base image bumps cannot break it.
COPY --from=builder /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# Copy app source
COPY . .

# Run as non-root user
RUN addgroup -S empulse && adduser -S empulse -G empulse \
    && mkdir -p /app/data && chown -R empulse:empulse /app
USER empulse

EXPOSE 8189

CMD ["uvicorn", "empulse.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8189"]
