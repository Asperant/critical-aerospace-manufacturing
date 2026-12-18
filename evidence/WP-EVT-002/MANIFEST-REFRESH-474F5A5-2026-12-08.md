# WP-EVT-002 evidence bundle integrity refresh — 2026-12-08

The partial real Core → transactional outbox → JetStream → Twin run remains
bound to source main `2984906c2b84d38690b32fabe5d7ddb3311f1575` and its original
run record. This refresh does not rerun tests, change the run result, or promote
any requirement evidence state.

Current main is `474f5a5a155810359734892158faa44c21617cec`. The bundle's only
stale artifact hashes were the shared RTM and trace registry. The RTM gained the
WP-EVT-002 evidence rows through PR #381 and unrelated ML-005 entries; the trace
registry was regenerated from that RTM. Canonical WP-EVT-002 requirements,
selected DoD, dependency gate, and WBS scope are unchanged. The refreshed
manifest records the current exact hashes while retaining the original run's
source revision and environment.

All other artifact hashes in the existing bundle were revalidated. The partial
acceptance boundary is unchanged: HTTP/BFF and Temporal propagation,
TEST-OBS-TRACEPROP, broader downstream adoption, and the remaining WP-owned
acceptance are still pending. Requirement evidence remains `EVIDENCE_PENDING`.
