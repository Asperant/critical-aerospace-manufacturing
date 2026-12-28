import { useCallback, useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";

import type { DiagnosticsResponse } from "../contract/generated";
import {
  DiagnosticsError,
  fetchDiagnostics,
} from "../diagnostics/diagnosticsClient";
import { useSession, useSessionActions } from "../session/SessionProvider";

type View =
  | { status: "loading" }
  | { status: "ready"; diagnostics: DiagnosticsResponse }
  | { status: "unavailable" }
  | { status: "error"; message: string };

function statusClass(status: string): string {
  if (status === "READY" || status === "KNOWN") return "status-good";
  if (status === "DEGRADED") return "status-warning";
  if (status === "UNAVAILABLE") return "status-critical";
  return "status-neutral"; // NO_DATA / UNKNOWN: absent, never healthy
}

function Badge({ value }: { value: string }) {
  return <span className={`status-badge ${statusClass(value)}`}>{value}</span>;
}

function Identity({
  diagnostics,
  worldId,
}: {
  diagnostics: DiagnosticsResponse;
  worldId: string | null;
}) {
  const { environment, release } = diagnostics;
  return (
    <section className="card" aria-labelledby="identity-heading">
      <div className="section-heading">
        <h2 id="identity-heading">What you are looking at</h2>
      </div>
      <dl className="compact-definition-list">
        <dt>Environment</dt>
        <dd>
          {environment.environment_id} ({environment.environment_class})
        </dd>
        <dt>Release</dt>
        <dd>
          {release.release_id ?? "not declared"}{" "}
          <Badge value={release.status} />
        </dd>
        <dt>BFF version</dt>
        <dd>{release.bff_version}</dd>
        <dt>World</dt>
        <dd>
          {worldId ?? "none selected — each view binds its world explicitly"}
        </dd>
        <dt>Generated at</dt>
        <dd>{diagnostics.generated_at}</dd>
      </dl>
    </section>
  );
}

function Capabilities({ diagnostics }: { diagnostics: DiagnosticsResponse }) {
  return (
    <section className="card" aria-labelledby="capabilities-heading">
      <div className="section-heading">
        <h2 id="capabilities-heading">Capability health</h2>
        <span className="section-status">
          System <Badge value={diagnostics.system_status} />
        </span>
      </div>
      <table aria-label="Capability health">
        <thead>
          <tr>
            <th scope="col">Deployable</th>
            <th scope="col">Criticality</th>
            <th scope="col">Status</th>
            <th scope="col">Detail</th>
          </tr>
        </thead>
        <tbody>
          {diagnostics.capabilities.map((item) => (
            <tr key={item.deployable}>
              <th scope="row">{item.deployable}</th>
              <td>{item.criticality}</td>
              <td>
                <Badge value={item.status} />
              </td>
              <td>{item.detail}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="muted-copy">
        NO_DATA means no health signal is available; it is never counted as
        healthy. This view is diagnostic only and grants no control.
      </p>
    </section>
  );
}

export function DiagnosticsPage() {
  const session = useSession();
  const { expire } = useSessionActions();
  const [params] = useSearchParams();
  const worldId = params.get("world_id")?.trim() || null;
  const [view, setView] = useState<View>({ status: "loading" });
  const [reloads, setReloads] = useState(0);
  const authenticated = session.status === "authenticated";

  useEffect(() => {
    if (!authenticated) return;
    const controller = new AbortController();
    fetchDiagnostics(controller.signal)
      .then((result) => {
        if (result.status === "ok")
          setView({ status: "ready", diagnostics: result.diagnostics });
        else if (result.status === "unauthenticated") expire();
        else setView({ status: "unavailable" });
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted) return;
        setView({
          status: "error",
          message:
            error instanceof DiagnosticsError
              ? error.message
              : "Diagnostics could not be loaded",
        });
      });
    return () => controller.abort();
  }, [authenticated, expire, reloads]);

  const refresh = useCallback(() => {
    setView({ status: "loading" });
    setReloads((count) => count + 1);
  }, []);

  return (
    <div className="diagnostics-page">
      <div className="page-heading">
        <h1>Diagnostics</h1>
        <button
          className="button"
          type="button"
          onClick={refresh}
          disabled={!authenticated}
        >
          Refresh
        </button>
      </div>
      {!authenticated ? (
        <p className="empty-copy">Sign-in required.</p>
      ) : view.status === "loading" ? (
        <div className="inline-state" role="status">
          <span className="spinner" aria-hidden="true" />
          Loading diagnostics…
        </div>
      ) : view.status === "unavailable" ? (
        <p role="alert">Diagnostics are not available from this BFF.</p>
      ) : view.status === "error" ? (
        <p role="alert">{view.message}</p>
      ) : (
        <>
          <Identity diagnostics={view.diagnostics} worldId={worldId} />
          <Capabilities diagnostics={view.diagnostics} />
        </>
      )}
    </div>
  );
}
