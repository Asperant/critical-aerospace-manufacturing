# DEP-041 integration readiness assessment

Date: 2026-12-19  
Dependency: `DEP-041` (`DN-CORE-CMDEXEC` → `DN-SIM-COREINT`)  
Required readiness: `INTEGRATION_READY`  
Canonical acceptance: “Core-validated physical commands executed by Simulator.”

## Verified producer/consumer path

The persisted Simulator physical-state correspondence from merged PR [#510](https://github.com/Asperant/critical-aerospace-manufacturing/pull/510) is consumed in the merged Core/Simulator/Twin path from PR [#383](https://github.com/Asperant/critical-aerospace-manufacturing/pull/383). PR #383's real integration test is `test_real_core_authorized_dispatch_projects_and_runs_in_simulator` in `ci/integration/test_core_simulator_twin.py`.

The test ran in CI run [50423013983](https://github.com/Asperant/critical-aerospace-manufacturing/actions/runs/50423013983), job `t1-integration`, at branch head `50c8f708abba91e3ba54e20a597070898d458816`; the job completed successfully. The tested code was subsequently merged by PR #383 at `62da460fb2f3c3314efa21746edd3269057ef0b6`. The test used disposable real PostgreSQL 18 and JetStream services.

The test publishes the Core dispatch through the transactional outbox and JetStream, then reads the exact persisted Simulator snapshot using `read_latest_physical_state_v1`. It binds the event's Core revision to the snapshot's Core revision while preserving the distinct Simulator-local revision, rejects wrong branch, stale snapshot and mismatched Core revision, submits the dispatch using the Simulator-local revision, and runs the operation to `COMPLETED`. The assertions confirm one dispatch execution and one completed lot operation.

## Readiness conclusion and scope

This satisfies DEP-041's stated `INTEGRATION_READY` criterion. The previous `DEP-041-REVISION-BINDING-IMPLEMENTATION-2026-12-19.md` accurately described the state before PR #383 merged; its statement that no positive real dispatch existed is superseded by the merged test and run above.

This assessment does not certify all WP-CORE-008 DoD items, full AV scenario coverage, production security acceptance, or any real-factory behavior. The WP remains governed by its separate post-merge DoD and lifecycle checks.
