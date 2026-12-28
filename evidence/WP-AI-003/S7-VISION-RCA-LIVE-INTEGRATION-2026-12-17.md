# S7 Vision to RCA live integration evidence

Date: 2026-12-17
Work package: WP-AI-003; producer boundary WP-VIS-001

## Executed path

`services/ai-intelligence/tests/test_vision_rca_integration.py` ran against the isolated live SeaweedFS S3 service. The test wrote a generated inspection image with the writer identity, read it through the reader identity, invoked the Vision inference function, and passed the resulting versioned `InspectionObservation` through the RCA evidence mapper. The mapper preserved observation ID, inspection run ID, and WorldID; the output explicitly remains a perception observation and not a quality disposition or cause.

Command:

```text
PYTHONPATH=services/ai-intelligence/src:services/vision-service/src:packages/artifacts/src:packages/contracts/src:packages/rag-corpus-registry/src uv run --project ci --locked python -m pytest -q services/ai-intelligence/tests/test_vision_rca_integration.py
```

Result: **1 passed** against the isolated SeaweedFS service on port 48333. Ruff passed; Pyright reported 0 errors, warnings, or informational diagnostics.

The generated image is an interface-test input. This is not model-performance or production-factory evidence. NATS delivery into an RCA runtime, authenticated Core/Twin evidence assembly, RAG evidence retrieval, and the complete GS-01 RCA path remain separate integration obligations.
