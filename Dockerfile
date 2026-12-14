FROM python:3.12-slim

# The slim image can lag Debian security updates. Keep the OpenSSL libraries,
# provider and command-line tools on the same patched release.
RUN apt-get update --error-on=any \
    && apt-get install -y --no-install-recommends --only-upgrade \
        libzstd1 libssl3t64 openssl openssl-provider-legacy \
    && rm -rf /var/lib/apt/lists/*

# uv drives dependency resolution and the runtime venv; installed via pip so
# we don't depend on an external image's COPY --from layer.
RUN pip install --no-cache-dir uv

WORKDIR /app

# Copy the package source before syncing: hatchling builds the local `hrag`
# wheel as part of `uv sync`, so pyproject.toml + uv.lock alone are not
# enough to resolve the project itself.
COPY pyproject.toml uv.lock ./
COPY src ./src
COPY data ./data

RUN uv sync --no-dev --extra gcp

RUN useradd --create-home --uid 10001 hrag \
    && chown -R hrag:hrag /app
USER hrag

EXPOSE 8080

# Start uvicorn from the venv built above. `uv run` re-resolved the lock file on every
# container start, which rebuilt the local wheel and downloaded dev tools (ruff, pygments)
# before serving: 5.72 s of startup against 3.22 s this way. See docs/scaling.md.
CMD ["/app/.venv/bin/uvicorn", "hrag.api:app", "--host", "0.0.0.0", "--port", "8080"]
