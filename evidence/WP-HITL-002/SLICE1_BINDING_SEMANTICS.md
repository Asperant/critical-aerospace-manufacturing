# WP-HITL-002 — binding semantics slice

Source commit: `0c2f3e257136a1a238e064f4b5b867b4cbdf0d21`
Base main: `20ea574cbcd104ad34f8808dcc8d4766b4c2a3a4`

The implementation adds an immutable typed binding value and a deterministic
comparison that returns `CURRENT` or `SUPERSEDED` with changed field names only.
The exact test command, output, static checks, exit codes and SHA-256 manifest are
in `runs/slice1-binding-0c2f3e2/`.

This is local component evidence for the binding slice. Automation persistence,
authenticated identity, request state transition, real service integration and
AV-SCEN-01/04/10 remain unexercised. The CI test-strategy row and canonical trace
update are pending because open PRs #180 and #332 edit the strategy and PRs #327
and #332 edit the RTM/trace files.
