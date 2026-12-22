# Skeleton (Phase 0); finalized in Phase 9. Not built or run yet: docker is not installed here.
FROM python:3.12-slim
RUN pip install --no-cache-dir uv==0.14.0 \
    && useradd --create-home --uid 1000 app \
    && mkdir /app && chown app /app
USER app
WORKDIR /app
COPY --chown=app pyproject.toml uv.lock ./
COPY --chown=app src ./src
RUN uv sync --no-dev --frozen
ENV PATH="/app/.venv/bin:$PATH"
EXPOSE 8000
