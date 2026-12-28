# Event consumer quarantine (DLQ), re-drive and replay

WP-EVT-004, FR-EVT-009 and FR-EVT-010. The flow is `Limited Retry → Quarantine → Alert → Resolution/Replay`. Each consumer keeps its own quarantine and ReplayRun tables in its private schema; there is no global DLQ. The Twin uses `twin_consumer.dead_letter` and `twin_consumer.replay_run`.

## What gets quarantined

| Failure | When | `failure_type` |
|---|---|---|
| Delivery has no readable identity (invalid bytes or JSON, no `event_id`) | First delivery | `POISON` |
| Admission or effect still fails on the binding's last broker delivery (`max_deliver`) | Final attempt | `RETRY_EXHAUSTED` |

The quarantine row is committed before the delivery is ACKed. If that write fails, the delivery is NAKed and redelivered, so nothing is dropped silently. The row keeps:
- the original bytes and `event_id`;
- the consumer scope;
- the attempt count;
- the first and last failure time;
- a single-line failure summary, at most 500 characters.

Replay deliveries are never quarantined. A failed replay delivery marks its ReplayRun `FAILED`.

## Alert

Each quarantine emits two signals:
- an ERROR log `consumer delivery quarantined` with `alert=cap.consumer.dead_letter`;
- the Twin gauge `twin_dead_letter_depth`.

Any depth above 0 means `status: ALERT`. A quarantined event is never treated as resolved (SRE-INV-06). Routing the alert to a notification channel depends on platform alert rules, which do not exist yet.

## Operator procedure (Twin)

Run inside the Twin container (`docker exec cap-platform-demo-twin-1 …`):

```
twin-dead-letters health          # depth, oldest age, counts per failure type
twin-dead-letters list            # open entries, oldest first (payload bytes are never printed)
twin-dead-letters redrive <id> --initiator <operator>
```

1. Find the cause from the summary, the logs and the event_id. Fix the code, the dependency or the schema. Never edit the quarantined row or the event.
2. Re-drive the entry. The re-drive:
   - runs the original bytes through the same admission, projection and processed-message ledger;
   - marks the entry `REDRIVEN` in the same transaction.

   An event that was already applied resolves as `duplicate` and has no second effect.
3. If the re-drive still fails, the entry stays `QUARANTINED` and the command exits 1.
4. A wrongly published fact is corrected with a new correction event, never through the DLQ.

## Replay

Replay is a recorded `ReplayRun`, never a hidden offset reset. Use `cap_event_consumer.replay.replay_range`. A ReplayRun records:
- `replay_id`;
- the source stream, subject and sequence range;
- the target consumer scope and its isolated target;
- the World and branch;
- the initiator and the purpose.

Guards:
- **Admission:** deliveries are admitted only while the run is `RUNNING`, for that consumer and target, and only for events of its World and branch. Anything else is refused and the run is marked `FAILED`.
- **Ledger:** replay uses its own ledger scope, `<scope>#replay@<target>`. The live ledger and canonical history are untouched, and repeating a replay into the same target applies nothing twice.
- **Retention:** a range the stream no longer retains fails explicitly. Rebuild the Twin from canonical sources instead (`twin-rebuild`, see `tools/recovery/twin_drill.py`).
- **Live side effects:** consumers with live side effects keep `allow_replay=False` and refuse replay (EV-INV-07).
