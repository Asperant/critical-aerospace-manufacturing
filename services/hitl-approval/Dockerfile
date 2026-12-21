FROM python:3.13.7-slim

WORKDIR /app
COPY packages/approval-audit /app/packages/approval-audit
COPY packages/service-auth /app/packages/service-auth
COPY services/hitl-approval /app/services/hitl-approval

RUN pip install --no-cache-dir \
    /app/packages/approval-audit \
    /app/packages/service-auth \
    /app/services/hitl-approval \
    && useradd --system --uid 10013 --no-create-home --home-dir /tmp --shell /usr/sbin/nologin cap-hitl \
    && chmod -R a+rX /app

ENV PYTHONUNBUFFERED=1
ENV CAP_HITL_CONTRACT_ROOT=/app/packages/approval-audit/contracts
USER 10013
EXPOSE 8080
CMD ["uvicorn", "hitl_approval.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8080"]
