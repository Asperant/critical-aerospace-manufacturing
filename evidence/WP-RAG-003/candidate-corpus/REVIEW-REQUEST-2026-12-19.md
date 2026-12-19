# Candidate corpus human review request

Status: **PENDING HUMAN REVIEW**. This request records review questions only; it
does not approve source rights, relevance judgments, ingestion, or retrieval
performance. FINAL remains sealed.

## Scope and traceability

- **WP-RAG-003 — FR-RAG-006, FR-RAG-010:** source/document provenance,
  chunk provenance, and citation/evidence resolution.
- **WP-RAG-007 — FR-RAG-009:** reproducible retrieval evaluation on reviewed
  DEV/CAL relevance judgments.
- **Review package:** `CANDIDATE-CORPUS-PENDING-REVIEW.json` and
  `RIGHTS-BASIS-PENDING-REVIEW.md` in this directory.
- **Retrieval profile:** approved BGE-M3 dense identity with existing lexical
  sparse retrieval and Qdrant hybrid RRF. No learned sparse model is proposed.

The campaign author is the WP-RAG-003 owner and must not self-approve these
rights or relevance decisions. The canonical sources inspected do not name a
separate accountable reviewer for this package; reviewer assignment is therefore
an outstanding human decision.

## Decision A — source usage rights

For each source below, the reviewer should record **APPROVED**, **REJECTED**, or
**NEEDS_CLARIFICATION** for retention and the proposed use: parsing,
normalization, chunking, embedding, local Qdrant indexing, citation, and DEV/CAL
retrieval evaluation. Confirm any restrictions on figures, tables, or
third-party content. `PUBLIC` distribution and `GOV_PUBLIC_USE_PERMITTED` in
NTRS metadata are review evidence, not an approval by this campaign.

| Source | NTRS document | PDF SHA-256 | Metadata SHA-256 | Current decision |
|---|---|---|---|---|
| `ntrs:19740010017` | *An investigation of chatter and tool wear when machining titanium* | `45802e731a08e096420e320ebee00e15c082a2960664b2f499ec1295860c9b9d` | `550716c922bdbc172bab62a9cc674c0d17cf0ba917b59b75cbc0ec422d88b7ac` | PENDING |
| `ntrs:19660016987` | *Machining and grinding of ultrahigh-strength steels and stainless steel alloys* | `0cb2d8147813a73946630e68e04cb61d959f9a1eccc91dfc34950dee19651148` | `a4517edd29d38bc7268dacfd557aaa0f6900c51db88343b46b37fa32cda1e6ac` | PENDING |

For each row, the rights reviewer must provide reviewer identity, UTC review
time, decision, terms/license reference, evidence reference, and any use
limitations. Until both source decisions permit the intended use, neither PDF
may enter an approved CorpusVersion or index.

## Decision B — DEV/CAL relevance

The current candidate judgments are based on titles and NTRS abstracts only;
there are no chunk IDs and no relevance labels. After source-rights approval and
versioned ingestion, a domain reviewer should assess the query against the
exact cited chunk IDs and record relevant and non-relevant judgments. Keep the
DEV and CAL assignments fixed; do not inspect, tune against, or report FINAL.

| Candidate query | Partition | Candidate source | Current decision |
|---|---|---|---|
| “What machining conditions and observations are discussed for chatter and tool wear when cutting titanium?” | DEV | `ntrs:19740010017` | PENDING; inspect exact versioned chunks |
| “Which machining and grinding topics are covered for ultrahigh-strength steels and stainless steel alloys?” | CAL | `ntrs:19660016987` | PENDING; inspect exact versioned chunks |

The domain reviewer must provide identity, UTC review time, query revision,
chunk IDs, per-chunk relevance labels, and evidence for the judgment. A query
may be rejected or rewritten with its revision recorded; do not silently change
the candidate query.

## State after review

Until both decision sets are recorded by accountable reviewers:

- source rights remain `PENDING_OWNER_REVIEW`;
- relevance remains `PENDING_DOMAIN_REVIEW`;
- sources remain `NOT_INGESTED`;
- no approved `CorpusVersion`, retrieval score, quality claim, or acceptance
  result exists.

