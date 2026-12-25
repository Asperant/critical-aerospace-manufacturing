FROM python:3.11.16-slim

WORKDIR /app
ENV PYTHONPATH=/app/services/ai-intelligence/src

COPY packages/contracts /app/packages/contracts
COPY packages/artifacts /app/packages/artifacts
COPY packages/agent-run-store /app/packages/agent-run-store
COPY packages/rag-corpus-registry /app/packages/rag-corpus-registry
COPY packages/service-auth /app/packages/service-auth
COPY services/ai-intelligence /app/services/ai-intelligence
COPY services/manufacturing-core/contracts /app/services/manufacturing-core/contracts
COPY services/manufacturing-simulator/contracts /app/services/manufacturing-simulator/contracts

COPY infra/compose/ai-intelligence/requirements.lock /app/requirements.lock
RUN pip install --no-cache-dir --require-hashes --extra-index-url https://download.pytorch.org/whl/cpu -r /app/requirements.lock \
    && pip install --no-cache-dir --no-deps --no-build-isolation \
    /app/packages/contracts \
    /app/packages/artifacts \
    /app/packages/agent-run-store \
    /app/packages/rag-corpus-registry \
    /app/packages/service-auth \
    /app/services/ai-intelligence \
    && pip check \
    && chmod -R a+rX /app \
    && useradd --system --uid 10001 --no-create-home cap

USER 10001:10001
ENV PYTHONUNBUFFERED=1
ENV CAP_AI_REPOSITORY_ROOT=/app

CMD ["uvicorn", "ai_intelligence.main:app", "--host", "0.0.0.0", "--port", "8086"]
