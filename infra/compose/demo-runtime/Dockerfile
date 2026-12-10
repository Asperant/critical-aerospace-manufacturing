FROM python:3.13.7-slim

WORKDIR /app
ENV PYTHONPATH=/app/services/manufacturing-core/src
COPY packages/contracts /app/packages/contracts
COPY packages/event-consumer /app/packages/event-consumer
COPY packages/artifacts /app/packages/artifacts
COPY packages/observability /app/packages/observability
COPY services/manufacturing-core /app/services/manufacturing-core
COPY services/manufacturing-simulator /app/services/manufacturing-simulator
COPY services/scheduler-service /app/services/scheduler-service
COPY services/vision-service /app/services/vision-service
COPY services/operational-twin /app/services/operational-twin
COPY services/operations-bff /app/services/operations-bff
COPY tools/demo-runtime /app/tools/demo-runtime

# WP-CICD-004 (NFR-REP-006): third-party dependencies come only from the hashed
# lock; the in-repo packages add none of their own (--no-deps) and build with the
# locked setuptools (--no-build-isolation), so nothing unpinned is fetched.
COPY infra/compose/demo-runtime/requirements.lock /app/requirements.lock
RUN pip install --no-cache-dir --require-hashes -r /app/requirements.lock \
    && pip install --no-cache-dir --no-deps --no-build-isolation \
    /app/packages/contracts \
    /app/packages/event-consumer \
    /app/packages/artifacts \
    /app/packages/observability \
    /app/services/manufacturing-core \
    /app/services/manufacturing-simulator \
    /app/services/scheduler-service \
    /app/services/vision-service \
    /app/services/operational-twin \
    /app/services/operations-bff \
    /app/tools/demo-runtime \
    && pip check

ENV PYTHONUNBUFFERED=1
