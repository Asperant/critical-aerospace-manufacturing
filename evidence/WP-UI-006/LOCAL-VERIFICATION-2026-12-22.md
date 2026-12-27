# WP-UI-006 local verification — 2026-12-22

This records local verification for the implementation at commit
`bc2a68960f2c22e620c3a4482f8afb510f4dd57f` (including the merge of current
`origin/main` `bc2a3c0c10815050970c186a156dc42a0d3e4f13`). These checks do not
establish live Keycloak-to-HITL runtime acceptance, AV-SCEN-04, or WP completion.

## Results

- `uv run --project services/operations-bff pytest services/operations-bff/tests -q` — **281 passed**. One existing Starlette/httpx deprecation warning.
- In the isolated `node:24.15.0-bookworm-slim` container, `npm run check` — contract synchronization, lint, formatting, typecheck, **140 frontend tests passed**, and production build passed.
- `uv run --project ci --locked mfgctl trace validate` — **PASS**.
- `uv run --project ci --locked mfgctl trace drift --strict` — **PASS**, no drift.
- `uv run --project ci --locked pytest tools/mfgctl/tests -q` — **114 passed**.
- `uv run --project ci --locked projectctl validate` — **PASS**; existing canonical-data warnings were emitted.
- `projectctl startability WP-UI-006` — **STARTABLE**; DEP-107 is READY. DEP-108 remains a later INTEGRATION gate.

The local checks above do not replace the current-head GitHub CI run or the
required post-merge integration and evidence gates.
