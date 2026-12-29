FROM python:3.13.18-slim

WORKDIR /app
ENV PYTHONPATH=/app/services/manufacturing-core/src
COPY packages/contracts /app/packages/contracts
COPY packages/event-consumer /app/packages/event-consumer
COPY packages/artifacts /app/packages/artifacts
COPY packages/observability /app/packages/observability
COPY packages/service-auth /app/packages/service-auth
COPY packages/scheduler-store /app/packages/scheduler-store
COPY packages/analysis-package /app/packages/analysis-package
COPY packages/approval-audit /app/packages/approval-audit
COPY packages/approval-binding /app/packages/approval-binding
COPY packages/authority-policy /app/packages/authority-policy
COPY services/manufacturing-core /app/services/manufacturing-core
COPY services/manufacturing-simulator /app/services/manufacturing-simulator
COPY services/scheduler-service /app/services/scheduler-service
COPY services/vision-service /app/services/vision-service
COPY services/operational-twin /app/services/operational-twin
COPY services/operations-bff /app/services/operations-bff
COPY services/automation /app/services/automation
COPY services/hitl-approval /app/services/hitl-approval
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
    /app/packages/service-auth \
    /app/packages/scheduler-store \
    /app/packages/analysis-package \
    /app/packages/approval-audit \
    /app/packages/approval-binding \
    /app/packages/authority-policy \
    /app/services/manufacturing-core \
    /app/services/manufacturing-simulator \
    /app/services/scheduler-service \
    /app/services/vision-service \
    /app/services/operational-twin \
    /app/services/operations-bff \
    /app/services/automation \
    /app/services/hitl-approval \
    /app/tools/demo-runtime \
    && pip check

ENV PYTHONUNBUFFERED=1

# WP-SEC-002: run as an unprivileged account. The services write only to /tmp
# (readiness markers), so no application path needs to be writable. The sources
# are made world-readable because a checkout made under umask 077 copies 0600 files.
RUN chmod -R a+rX /app && useradd --system --uid 10001 --no-create-home --home-dir /tmp --shell /usr/sbin/nologin cap
ENV HOME=/tmp
USER 10001
