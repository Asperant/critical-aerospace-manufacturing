import { useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useSession } from "../session/SessionProvider";
import { inspectionClient, type Observation } from "./inspectionClient";
import "./inspection.css";

function Frame({
  o,
  boxes,
  masks,
  focus,
}: {
  o: Observation;
  boxes: boolean;
  masks: boolean;
  focus: string;
}) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const [state, set] = useState("Loading image…");
  useEffect(() => {
    const ctrl = new AbortController();
    const client = inspectionClient(
      o.context.world_id,
      o.observation_id,
      ctrl.signal,
    );
    async function paint() {
      const target = canvas.current!;
      const img = await client.bitmap();
      if (ctrl.signal.aborted) {
        img.close();
        return;
      }
      const w = img.width,
        h = img.height;
      target.width = w;
      target.height = h;
      const ctx = target.getContext("2d")!;
      ctx.drawImage(img, 0, 0);
      img.close();
      const layer = document.createElement("canvas");
      layer.width = w;
      layer.height = h;
      const overlay = layer.getContext("2d")!;
      for (const [index, d] of o.defects.entries()) {
        if (focus && focus !== d.defect_id) continue;
        const unknown = d.open_set_decision === "UNKNOWN_REVIEW_REQUIRED";
        const color = unknown ? "#ffbd55" : "#43ecf8";
        if (masks && d.mask_artifact) {
          const mask = await client.bitmap(d.defect_id);
          try {
            if (ctrl.signal.aborted) return;
            if (mask.width !== w || mask.height !== h) throw Error("Mask size");
            overlay.clearRect(0, 0, w, h);
            overlay.drawImage(mask, 0, 0);
            const pixels = overlay.getImageData(0, 0, w, h);
            const a = pixels.data;
            for (let k = 0; k < a.length; k += 4) {
              const v = a[k];
              if (
                (v !== 0 && v !== 255) ||
                a[k + 1] !== v ||
                a[k + 2] !== v ||
                a[k + 3] !== 255
              )
                throw Error("Mask values");
              a[k] = unknown ? 255 : 67;
              a[k + 1] = unknown ? 189 : 236;
              a[k + 2] = unknown ? 85 : 248;
              a[k + 3] = v ? 145 : 0;
            }
            overlay.putImageData(pixels, 0, 0);
            ctx.drawImage(layer, 0, 0);
          } finally {
            mask.close();
          }
        }
        const b = d.localization;
        if (boxes && b) {
          const x = b.x * w,
            y = b.y * h,
            size = Math.max(12, Math.round(Math.max(w, h) / 46));
          ctx.lineWidth = Math.max(2, size / 7);
          ctx.strokeStyle = color;
          ctx.strokeRect(x, y, b.width * w, b.height * h);
          ctx.font = "bold " + size + "px sans-serif";
          const label = String(index + 1);
          const width = ctx.measureText(label).width + 8;
          const left = Math.min(x, w - width),
            top = y > size + 6 ? y - size - 6 : y;
          ctx.fillStyle = color;
          ctx.fillRect(left, top, width, size + 6);
          ctx.fillStyle = "#07111f";
          ctx.fillText(label, left + 4, top + size + 1);
        }
      }
      if (!ctrl.signal.aborted) set("");
    }
    void paint().catch(() => {
      if (!ctrl.signal.aborted)
        set("Image or overlay unavailable. Try disabling masks.");
    });
    return () => ctrl.abort();
  }, [o, boxes, masks, focus]);
  return (
    <div className="ix-stage">
      {state && <p role="status">{state}</p>}
      <canvas
        hidden={!!state}
        ref={canvas}
        aria-label="Inspection image and selected overlays"
      />
    </div>
  );
}
function Viewer({ o }: { o: Observation }) {
  const [boxes, toggleBoxes] = useState(true),
    [masks, toggleMasks] = useState(true),
    [focus, select] = useState("");
  const p = o.pipeline_identity,
    r = o.source_artifact;
  return (
    <>
      <div className="ix-summary">
        <strong>{o.outcome.replaceAll("_", " ")}</strong> ·{" "}
        {o.data_quality.status} {o.data_quality.flags.join(" · ")}{" "}
        {o.review_required && <b>REVIEW REQUIRED</b>}
      </div>
      <div className="ix-grid">
        <section>
          <div className="ix-tools">
            <label>
              <input
                type="checkbox"
                checked={boxes}
                onChange={() => toggleBoxes(!boxes)}
              />{" "}
              Boxes
            </label>
            <label>
              <input
                type="checkbox"
                disabled={!o.defects.some((d) => d.mask_artifact)}
                checked={masks && o.defects.some((d) => d.mask_artifact)}
                onChange={() => toggleMasks(!masks)}
              />{" "}
              Masks
            </label>
            <button disabled={!focus} onClick={() => select("")}>
              Show all
            </button>
          </div>
          <Frame
            key={JSON.stringify([boxes, masks, focus])}
            {...{ o, boxes, masks, focus }}
          />
        </section>
        <aside>
          <h2>Findings · {o.defects.length}</h2>
          <p>
            Image anomaly score {o.image_anomaly_score ?? "—"} ·{" "}
            {o.confidence_calibration}
          </p>
          {o.defects.map((d, i) => (
            <button
              className="ix-item"
              key={d.defect_id}
              aria-pressed={focus === d.defect_id}
              onClick={() => select(focus === d.defect_id ? "" : d.defect_id)}
            >
              <strong>
                {i + 1} · {d.class_label ?? "UNKNOWN / OOD"}
              </strong>
              <span>{d.open_set_decision.replaceAll("_", " ")}</span>
              <span>
                Class confidence{" "}
                {d.class_confidence === null
                  ? "—"
                  : (100 * d.class_confidence).toFixed(1) + "%"}{" "}
                · Anomaly {d.anomaly_score ?? "—"}
              </span>
              <span>
                {d.localization ? "Box" : "No box"} ·{" "}
                {d.mask_artifact ? "Mask" : "No mask"}
              </span>
            </button>
          ))}
          <p>
            Model evidence only. Quality disposition requires a separate
            decision.
          </p>
        </aside>
      </div>
      <section className="ix-origin">
        <h2>Provenance</h2>
        <p>
          {p.models
            .map((m) => m.model_package_id + " · " + m.model_version)
            .join(" / ")}
        </p>
        <p>
          Preprocessing {p.preprocessing_version} · Thresholds{" "}
          {p.threshold_policy_version} · {o.inference.completed_at}
        </p>
        <code>
          {r.artifact_type} · {r.artifact_id} · v{r.version} · SHA-256{" "}
          {r.checksum.value}
        </code>
      </section>
    </>
  );
}
function Load({ world, id }: { world: string; id: string }) {
  const [result, set] = useState<Observation | null | false>(null);
  useEffect(() => {
    const ctrl = new AbortController();
    void inspectionClient(world, id, ctrl.signal)
      .observation()
      .then((o) => {
        if (!ctrl.signal.aborted) set(o);
      })
      .catch(() => {
        if (!ctrl.signal.aborted) set(false);
      });
    return () => ctrl.abort();
  }, [world, id]);
  if (result === false)
    return (
      <p role="alert">
        Inspection unavailable. Check the world, observation ID and access
        scope.
      </p>
    );
  return result ? (
    <Viewer o={result} />
  ) : (
    <p role="status">Loading inspection…</p>
  );
}
export function InspectionPage() {
  const session = useSession();
  const [params, change] = useSearchParams();
  const [attempt, retry] = useState(0);
  const world = params.get("world_id")?.trim() ?? "",
    id = params.get("observation_id")?.trim() ?? "";
  return (
    <div className="ix">
      <small>QUALITY / VISION</small>
      <h1>Inspection viewer</h1>
      {session.status !== "authenticated" ? (
        <p>
          {session.status === "loading"
            ? "Checking session…"
            : "Sign in to inspect evidence."}
        </p>
      ) : (
        <>
          <form
            key={params.toString()}
            onSubmit={(e) => {
              e.preventDefault();
              const form = new FormData(e.currentTarget);
              change({
                world_id: String(form.get("world_id")).trim(),
                observation_id: String(form.get("observation_id")).trim(),
              });
              retry((n) => n + 1);
            }}
          >
            <label>
              World
              <input
                required
                maxLength={256}
                name="world_id"
                defaultValue={world}
              />
            </label>
            <label>
              Observation ID
              <input
                required
                maxLength={256}
                name="observation_id"
                defaultValue={id}
              />
            </label>
            <button>Open inspection</button>
          </form>
          {world && id ? (
            <Load
              key={JSON.stringify([
                session.session.actor.actor_id,
                session.session.environment_id,
                session.session.authenticated_at,
                world,
                id,
                attempt,
              ])}
              world={world}
              id={id}
            />
          ) : (
            <p>Enter a world and observation ID to view inspection evidence.</p>
          )}
        </>
      )}
    </div>
  );
}
