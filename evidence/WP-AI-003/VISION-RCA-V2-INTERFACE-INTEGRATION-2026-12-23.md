# WP-AI-003 Vision-to-RCA v2 interface integration

**Run date:** 2026-12-23 UTC  
**Source revision:** `ba4deded64be50c288af6a4426783ca00dd30f9e`  
**Test:** `services/ai-intelligence/tests/test_vision_rca_integration.py::test_live_vision_observation_is_bound_as_rca_evidence`  
**Result:** 1 passed

The test used an isolated SeaweedFS 3.80 container and temporary, least-privilege
test-only S3 identities. It stored a generated interface-test image, passed the
artifact reference through the existing Vision inspection pipeline, mapped the
result to operational Evidence, built an `ai.root-cause-assessment.v2` output,
and validated the output against the exact world. With no corroborating process
or genealogy evidence supplied, the output had no cause hypotheses, retained an
explicit unavailable-source gap, and reported `INSUFFICIENT_EVIDENCE`.

The temporary container and credentials were removed after the test. No shared
profile, user dataset, model package, label set, or performance result was used.

This is interface-integration evidence for artifact-backed Vision output to the
RCA v2 contract. Vision inspection ran in-process; this does not verify the
deployed Vision JetStream worker, authenticated observation-query HTTP service,
provider orchestration, full AV-SCEN/GS-01 flow, model accuracy, or research
baseline performance. The generated image is not held-out research data.
