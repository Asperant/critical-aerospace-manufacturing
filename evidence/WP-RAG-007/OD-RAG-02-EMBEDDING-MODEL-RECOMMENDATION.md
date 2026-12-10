# OD-RAG-02 embedding model recommendation

Status: recommendation for owner decision; **not an authorization or production selection**.

## Recommended candidate

- Model identity: `BAAI/bge-m3`, pinned to an immutable model-repository revision before any production index is built.
- License: MIT, as declared by the model card and FlagEmbedding project.
- Published profile: 569 million parameters, 2.27 GB model size, 1,024-dimensional dense vectors, up to 8,192 input tokens, and multilingual dense, sparse, and ColBERT outputs.
- Retrieval fit: implement its dense output behind the existing `DenseEncoder` interface and retain the current deterministic corpus-specific lexical vocabulary for the mandatory BM25/lexical baseline. Qdrant's current named `dense` and `lexical` vectors can hold those independent signals and be fused by the existing hybrid profile. Do not use model sparse token weights until a reviewed token-ID mapping and a separate ablation arm are specified.
- Runtime budget: reserve at least 8 GiB RAM for a CPU inference worker as an engineering starting estimate (the published 2.27 GB weights do not include runtime, tokenizer, or batch memory). GPU is optional; GPU memory and throughput must be measured before setting a GPU profile. Keep the model process separate from Qdrant's current 512 MiB service allocation.
- Compatibility: the existing `RetrievalProfile` already records model ID, model version, vector dimension, corpus version, and collection identity. The new model identity creates a separate collection/profile; existing indexes remain untouched. Query and passage prefixes, normalization, batch size, and exact model revision must become part of the approved profile before indexing.

## Evaluation consequences

Approval would enable RAG-B2 dense and RAG-B3 hybrid for a pinned 1,024-dimensional profile. Compare B0 no retrieval, B1 the existing lexical baseline, B2 dense, B3 lexical+dense hybrid, and the proposed profile on the same owner-approved CorpusVersion and reviewed query/relevance set. Report Recall@k, MRR@k, nDCG@k, per-language slices, query-set/model/profile hashes, and retrieval latency. Do not use fixture-query results as research acceptance. If a reviewed Turkish/English evaluation set is not available, multilingual capability remains a candidate rationale, not demonstrated performance.

## Decision requested

Authorize or reject `BAAI/bge-m3` for the production dense-embedding profile and confirm the initial CPU deployment budget (recommended: 8 GiB RAM per inference worker). Until then, production B2/B3/proposed runs remain `WAITING_DECISION`; the existing lexical path and software tests remain usable. Authorization alone does not resolve OD-RAG-02's other open corpus, parser/chunking, context-budget, threshold, security-label, promotion, and multilingual-evaluation decisions.

## References

- [BAAI/bge-m3 model card](https://huggingface.co/BAAI/bge-m3)
- [BGE-M3 implementation and license](https://github.com/FlagOpen/FlagEmbedding)
- [BGE-M3 technical report](https://arxiv.org/abs/2402.03216)
