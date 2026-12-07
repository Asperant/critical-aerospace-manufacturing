# WP-HITL-003 local freshness-component verification

Source revision: `dd5caabe78f38b8894f8194166f1924ed47527c7`.
Base revision: `20ea574cbcd104ad34f8808dcc8d4766b4c2a3a4`.

The expiry/binding/replay component passed 11 focused tests, Ruff lint and
format checks, Pyright, `projectctl startability WP-HITL-003`,
`projectctl validate`, and `git diff --check`. The test-strategy validator exited
1 because the new test file is not in a declared suite. Open PR #332 also edits
the shared registry, so registration is deferred to avoid an overlapping write.
The captured command outputs, exit codes and PR snapshot are in this directory.

This is local semantic-component evidence only. The module requires explicit
risk-class expiry limits and a durable atomic nonce store from the runtime; it
implements neither policy values nor the production store. The exact expiry
durations remain deferred by the canonical specification. The exact binding
verifier is injected but not yet adapted to the WP-HITL-002 binding package.
No GitHub CI or PR was run. AV-SCEN-04, AV-SCEN-10, BENCH-RQ3-001 and durable
runtime acceptance remain pending. This does not establish WP completion.
