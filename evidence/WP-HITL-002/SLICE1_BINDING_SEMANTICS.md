# WP-HITL-002 — binding semantics slice

Source commit: `0c2f3e257136a1a238e064f4b5b867b4cbdf0d21`
Base main: `20ea574cbcd104ad34f8808dcc8d4766b4c2a3a4`

The implementation adds an immutable typed binding value and a deterministic
comparison that returns `CURRENT` or `SUPERSEDED` with changed field names only.
The exact test command, output, static checks, exit codes and SHA-256 manifest are
preserved byte-for-byte in `runs/slice1-binding-0c2f3e2.tar.gz`; the adjacent
`.sha256` file binds the archive. Extract the archive under `runs/` to verify the
original manifest.

This is local component evidence for the binding slice. Automation persistence,
authenticated identity, request state transition, real service integration and
AV-SCEN-01/04/10 remain unexercised. This initial snapshot predates the later
expanded binding implementation and the current-main verification recorded in
`LOCAL-RUN-CURRENT-MAIN-AA9D138-20261208/`. The strategy and trace updates that
were pending at the time of this snapshot are included in the current branch.
