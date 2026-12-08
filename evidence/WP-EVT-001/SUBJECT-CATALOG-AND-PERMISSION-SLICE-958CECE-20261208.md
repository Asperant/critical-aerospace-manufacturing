# WP-EVT-001 Core subject catalog and publisher-permission slice

Execution date: 2026-12-08  
Implementation base: `f9ca8bb726cf70003d571e8394ae22e65619d745`  
Implementation commit: `958cece682265ae0056c75589dbc94b258587851`  
Branch: `wp/WP-EVT-001-core-subject-bindings`

## Implemented

The checked-in StreamDefinition catalog binds all three active asynchronous
Core domain-event contract versions to distinct exact subjects:

| Contract | Subject | Canonical publisher |
|---|---|---|
| `core.lot-dispatch-authorized.v1` | `cap.production.lot-dispatch-authorized.v1` | `manufacturing-core` |
| `core.lot-held.v1` | `cap.production.lot-held.v1` | `manufacturing-core` |
| `core.lot-held.v2` | `cap.production.lot-held.v2` | `manufacturing-core` |

The committed-catalog test resolves bindings against the current contract
registry and producer-authority manifest, asserts complete active Core-event
coverage and unique subjects, and verifies the deterministic publisher
allowlist denies other producers and wildcard subjects. RTM references and the
generated trace projection now point to the committed catalog. No payload
schema, event identity, ownership, consumer implementation, or runtime
configuration changed.

## Verification performed

All commands ran in the isolated WP worktree against implementation commit
`958cece`'s unchanged source tree:

| Check | Result |
|---|---|
| Focused contract registry/catalog/CI/publisher-permission pytest set | PASS — 172 passed |
| Ruff check and format check for modified test | PASS |
| Pyright for modified test | PASS — 0 errors, warnings, or informations |
| `python ci/scripts/check_test_strategy.py` | PASS — 225 files, 83 suites, 0 violations |
| `projectctl validate` | PASS — documentation-only execution status; existing warnings remain |
| `mfgctl trace validate --json` | PASS — no findings |
| `mfgctl trace drift --strict` | PASS — no drift |
| `git diff --check` | PASS |

## Acceptance still pending

This is not a DONE claim. The package currently derives a pure exact publisher
permission projection; it does not install/authenticate NATS service identities
or enforce broker ACLs. Existing Core outbox and Twin integration still use
their existing broad transport binding and must be adopted in their own
canonical WP scopes. No real Core-to-NATS-to-consumer acceptance was performed
for these new exact subject bindings in this slice.

The current `projectctl check-done WP-EVT-001` result is `UNKNOWN` with
`DOD-WP-01` and `DOD-WP-05` missing. Required next work is to integrate this
catalog with the applicable Core publisher/consumer path, exercise exact
subject permissions against isolated real JetStream, and complete the
applicable post-merge acceptance. Runtime broker identity/ACL deployment
remains a separate platform integration obligation.
