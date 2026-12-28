# Replay fixture

`protected_action_history_c09c78fc.json`: one approved protected action, recorded so that a change to
the workflow's input handling is replayed against history made before it
(`test_temporal_admission.py`).

- Recorded on unchanged source `c09c78fc240d35d89d1d7726ced4c5eebf2860ec`.
- Temporal Python SDK 1.38.0, hash-pinned time-skipping test server 1.42.0.
- Synthetic approval, policy, command and effect ports (the test doubles). No real system.
- Every `identity` field (process and host names) was replaced by `fixture` before the file was written.
- SHA-256 `e4ed4e4f1364f7b6b451f34312e57959ae7bdc637b3d714401e471296a5764e3`.
- Original and recording script: `tasks/WP-AUTO-001/admission-fix-20261219/` in the implementer's private workspace, not in this repository.

It is test data: not production runtime state and not deployment or acceptance evidence. Do not
re-record it with newer code; that would remove what it checks.
