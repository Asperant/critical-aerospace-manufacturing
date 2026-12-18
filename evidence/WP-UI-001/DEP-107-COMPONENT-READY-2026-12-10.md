# DEP-107 component readiness evidence

- Producer: `DN-UI-SHELL` / `WP-UI-001`.
- Consumer: `DN-UI-APPROVAL`; edge: `DEP-107` (`HARD + START`, `COMPONENT_READY`).
- Tested source: main revision `b0d65ba1a5a9f61ae667c91f16e3ca5d08c4c146`.
- Canonical predicate: “shell routing + auth session in place.”

## Evidence

- The React shell mounts `BrowserRouter` and `SessionProvider`, defines the
  overview/demo/system routes, and loads the server-derived BFF session. The
  browser uses the BFF session cookie and does not store identity tokens.
- Exact-main GitHub CI run
  [48597579876](https://github.com/Asperant/critical-aerospace-manufacturing/actions/runs/48597579876)
  passed `t1-unit` step `Frontend component tests (WP-UI-001)`, the frontend
  static step (lint/format/typecheck/build), and `t1-contract` step `Operations
  BFF v1 contract tests and typing (WP-UI-001)`.

This satisfies only `DEP-107` at `COMPONENT_READY`. It does not claim a live
Keycloak login or integration acceptance; those remain under `DEP-108`.
It does not mark `WP-UI-001` or `WP-UI-006` DONE.
