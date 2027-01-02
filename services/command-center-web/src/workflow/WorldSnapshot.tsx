import { useEffect, useState } from "react";

import type { FacilityStateResponse } from "../contract/generated";
import {
  fetchFacilityState,
  FacilityStateError,
  type FacilityStateResult,
} from "../facilityState/facilityStateClient";
import { useSession, useSessionActions } from "../session/SessionProvider";

type Snapshot =
  | { status: "ready"; state: FacilityStateResponse }
  | { status: "error"; message: string };

function toSnapshot(
  result: Exclude<FacilityStateResult, { status: "unauthenticated" }>,
  worldId: string,
): Snapshot {
  switch (result.status) {
    case "ok":
      return result.state.meta.world.world_id === worldId
        ? { status: "ready", state: result.state }
        : {
            status: "error",
            message:
              "The facility-state reply does not match the requested world.",
          };
    case "invalid":
      return {
        status: "error",
        message: `The facility-state request was rejected: ${result.message}`,
      };
    case "unavailable":
      return {
        status: "error",
        message: result.sources.length
          ? `The facility state is unavailable. Unavailable sources: ${result.sources.join(", ")}.`
          : "The facility state is unavailable.",
      };
  }
}

function SnapshotView({ state }: { state: FacilityStateResponse }) {
  const { meta, facility } = state;
  const facts: [string, string][] = [
    ["World", meta.world.world_id],
    ...(meta.world.simulation_run_id
      ? [["Simulation run", meta.world.simulation_run_id] as [string, string]]
      : []),
    ...(meta.world.branch_id
      ? [["Branch", meta.world.branch_id] as [string, string]]
      : []),
    ["Revision", meta.revision],
    ["As of", meta.as_of],
    ["Generated at", meta.generated_at],
    ["Freshness", meta.freshness],
  ];
  return (
    <>
      <dl className="workflow-facts" aria-label="Snapshot metadata">
        {facts.map(([term, value]) => (
          <div key={term}>
            <dt>{term}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
      {meta.freshness !== "FRESH" ? (
        <p className="workflow-error" role="note">
          This snapshot may be out of date ({meta.freshness}).
        </p>
      ) : null}

      <div className="table-scroll">
        <table aria-label="Snapshot sources">
          <caption>Sources</caption>
          <thead>
            <tr>
              <th scope="col">Source</th>
              <th scope="col">Revision</th>
              <th scope="col">As of</th>
              <th scope="col">Freshness</th>
            </tr>
          </thead>
          <tbody>
            {meta.sources.map((source) => (
              <tr key={source.source}>
                <th scope="row">{source.source}</th>
                <td>{source.revision}</td>
                <td>{source.as_of}</td>
                <td>{source.freshness}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {facility.equipment.length === 0 ? (
        <p>
          This snapshot lists no equipment. An empty list is not evidence about
          any equipment or effect.
        </p>
      ) : (
        <div className="table-scroll">
          <table aria-label="Snapshot equipment">
            <caption>Equipment</caption>
            <thead>
              <tr>
                <th scope="col">Equipment</th>
                <th scope="col">Equipment state</th>
                <th scope="col">Maintenance</th>
                <th scope="col">Revision</th>
                <th scope="col">Epistemic class</th>
                <th scope="col">Freshness</th>
              </tr>
            </thead>
            <tbody>
              {facility.equipment.map((item) => (
                <tr key={item.equipment_id}>
                  <th scope="row">{item.equipment_id}</th>
                  <td>{item.equipment_state}</td>
                  <td>{item.maintenance_state}</td>
                  <td>{item.revision}</td>
                  <td>{item.epistemic_class}</td>
                  <td>{item.freshness}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {facility.lots.length === 0 ? (
        <p>
          This snapshot lists no lots. An empty list is not evidence about any
          lot or effect.
        </p>
      ) : (
        <div className="table-scroll">
          <table aria-label="Snapshot lots">
            <caption>Lots</caption>
            <thead>
              <tr>
                <th scope="col">Lot</th>
                <th scope="col">Lifecycle</th>
                <th scope="col">Execution</th>
                <th scope="col">Hold</th>
                <th scope="col">Route position</th>
                <th scope="col">Revision</th>
                <th scope="col">Epistemic class</th>
                <th scope="col">Freshness</th>
              </tr>
            </thead>
            <tbody>
              {facility.lots.map((lot) => (
                <tr key={lot.lot_id}>
                  <th scope="row">{lot.lot_id}</th>
                  <td>{lot.lifecycle_state}</td>
                  <td>{lot.execution_state}</td>
                  <td>{lot.hold_state}</td>
                  <td>
                    {lot.route_position.route_id} ·{" "}
                    {lot.route_position.visit_id} · position{" "}
                    {lot.route_position.position} ·{" "}
                    {lot.route_position.operation_class_id}
                  </td>
                  <td>{lot.revision}</td>
                  <td>{lot.epistemic_class}</td>
                  <td>{lot.freshness}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}

/**
 * Read-only facility state of the looked-up world, read once per lookup. It is
 * independent of the workflow history and never feeds effect verification.
 */
export function WorldSnapshot({
  worldId,
  correlationId,
}: {
  worldId: string;
  correlationId: string;
}) {
  const session = useSession();
  const { expire } = useSessionActions();
  const key =
    worldId && correlationId ? JSON.stringify([worldId, correlationId]) : "";
  const [result, setResult] = useState<{
    key: string;
    snapshot: Snapshot;
  } | null>(null);
  // Only the reply for the lookup on screen is ever shown.
  const snapshot = key && result?.key === key ? result.snapshot : null;

  useEffect(() => {
    if (!worldId || !correlationId) return;
    const controller = new AbortController();
    const lookup = JSON.stringify([worldId, correlationId]);
    void fetchFacilityState({ worldId }, controller.signal)
      .then((reply) => {
        if (controller.signal.aborted) return;
        if (reply.status === "unauthenticated") {
          expire();
          return;
        }
        setResult({ key: lookup, snapshot: toSnapshot(reply, worldId) });
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted) return;
        setResult({
          key: lookup,
          snapshot: {
            status: "error",
            message:
              error instanceof FacilityStateError
                ? `${error.message}.`
                : "The facility state could not be loaded.",
          },
        });
      });
    return () => {
      controller.abort();
      // Returning to an earlier lookup must read again, not replay it.
      setResult(null);
    };
  }, [worldId, correlationId, expire]);

  let body;
  if (session.status === "unauthenticated")
    body = <p>Sign-in is required. No world snapshot is shown.</p>;
  else if (!key)
    body = <p>No world snapshot is read until a lookup is entered.</p>;
  else if (snapshot === null)
    body = <p role="status">Loading the current world snapshot…</p>;
  else if (snapshot.status === "error")
    body = (
      <p className="workflow-error" role="alert">
        {snapshot.message} No world snapshot is shown.
      </p>
    );
  else body = <SnapshotView state={snapshot.state} />;

  return (
    <section
      className="card workflow-snapshot"
      aria-labelledby="snapshot-heading"
    >
      <h2 id="snapshot-heading">Current Twin-backed world snapshot</h2>
      <p className="workflow-legend">
        Separate from the workflow history. It describes the world as reported
        when this lookup was read and is not evidence that any workflow action
        caused an effect. It is not refreshed automatically.
      </p>
      {body}
    </section>
  );
}
