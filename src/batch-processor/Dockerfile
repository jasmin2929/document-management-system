FROM python:3.13-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
COPY batch-processor/requirements.txt .
RUN pip install -r requirements.txt
COPY batch-processor/batch_processor ./batch_processor

# Tests run on every build: the build fails if a test fails or coverage drops below 70%
FROM base AS test
COPY batch-processor/requirements-dev.txt batch-processor/pyproject.toml ./
RUN pip install -r requirements-dev.txt
COPY batch-processor/tests ./tests
COPY batch-processor/samples ./samples
RUN pytest --cov=batch_processor --cov-report=term-missing tests && touch /tmp/tests-passed

FROM base AS runtime
COPY --from=test /tmp/tests-passed /tmp/tests-passed
# /data is owned by the service user, so a named volume mounted there inherits that ownership
RUN useradd --create-home --uid 1000 batch \
    && mkdir -p /data/input /data/archive /data/error \
    && chown -R batch:batch /data
USER batch
CMD ["python", "-m", "batch_processor"]
