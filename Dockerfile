FROM python:3.12-slim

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
# container start, which added about 16 s to a measured cold start and pulled dev tools
# (ruff) in at boot. See docs/scaling.md.
CMD ["/app/.venv/bin/uvicorn", "hrag.api:app", "--host", "0.0.0.0", "--port", "8080"]
