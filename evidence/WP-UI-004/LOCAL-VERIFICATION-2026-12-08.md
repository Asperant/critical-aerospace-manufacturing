# WP-UI-004 local verification — 2026-12-08

Source commit: `d132caa2d8ea7c808a7834b7485645f006de2cd6` (`[WP-UI-004] Register RCA workspace verification and trace evidence`)

Current main base: `d20896888e2e833378beebb0fbf76fcfce295a05` (`[WP-CORE-007] Bind current-main PostgreSQL role evidence`)

## Verification performed

- `projectctl context WP-UI-004` — confirmed scope FR-UI-004, deliverables, DoD and dependency edges.
- `projectctl startability WP-UI-004` — `STARTABLE`; no unresolved HARD + START dependency.
- `projectctl validate` — PASS (180 work packages).
- `npm run check` in `services/command-center-web` with the pinned Node 24.21.0 runtime — PASS: contract type sync, ESLint, Prettier, TypeScript, 102 Vitest tests and production build.
- `E2E_PORT=18704 npm run e2e -- e2e/investigation.spec.ts` — PASS in Chromium and Firefox (2/2), against the isolated real Operations BFF process with fixture Core/Twin readers. It verifies the unavailable-assessment state does not present a root cause as confirmed.
- `ci/scripts/check_test_strategy.py` — PASS: 226 test files in 84 suites, zero violations.
- `cap_trace drift --strict` and `cap_trace validate` — PASS: no RTM/registry drift; 306 requirements and 3,218 trace edges.

The Node archive was fetched to `/tmp`, checked against the official Node.js v24.21.0 SHA-256 manifest (`fd8e59d5a511510f6a298afb548f18c7d2b1be404d8b4a27d94fbe49f56cb2d6`) and was not added to the repository. Component fixtures and the BFF harness are test-only; no manufacturing or inspection evidence is claimed.

## Remaining acceptance

The current `operations-bff` OpenAPI and implementation expose no RCA assessment query or Evidence source resolver. The route therefore shows an explicit unavailable state when no assessment is supplied. The typed view model, evidence panels, abstention handling and callback interface are implemented, but live assessment loading and canonical source-record navigation remain unintegrated. `AV-SCEN-01`, `DEMO-GS01-001`, real downstream integration acceptance and post-merge validation remain pending.

This is local verification only. GitHub Actions results and final requirement evidence are not claimed here; FR-UI-004 remains `EVIDENCE_PENDING`.
