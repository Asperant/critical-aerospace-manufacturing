# DEP-070 START readiness binding

- Dependency: `DEP-070`, `DN-RAG-CORPUS` to `DN-RAG`, HARD + START, required `COMPONENT_READY`.
- Predicate: a versioned `CorpusVersion` has been ingested.
- Run: `RUN-RAG-001-COMPONENT-READY-20261208` (`PASS_LOCAL_REAL_COMPONENT_INGESTION`).
- Evidence bundle: `EVID-WP-RAG-001-COMPONENT-READY-20261208`.
- Source revision: `cfe60cd1b5e32ed512a51a40a9aa40919bf5ff1d`; its RAG registry, ingestion and test files match the merged main tree.
- Exact corpus: `cv_bbe22ead92779f24b0b5caaad632b33eecae8af597035470101ba312d60d48a9`.
- Exact member: reviewed `DocumentVersion` `dv_93bfe343e92f475bbbe02fa7b00db7ad2f6c99281d0fefc4e0abb544103f7143`.
- The run records PostgreSQL membership read-back, 75 page-preserving chunks, verified public-use rights for NASA-TM-X-64830, and a runtime role without DDL privileges. PR #347 required CI passed.

This binds only the existing DEP-070 START predicate. It does not claim the full eight-family corpus, Qdrant retrieval acceptance, formal RetrievalProfile evaluation, AV-SCEN-01 acceptance, or WP-RAG-001 DONE.
