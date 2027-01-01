import { fetchWithDeadline } from "../http/fetchWithDeadline";

const INSPECTION_URL = "/v1/inspections";
const IMAGE_URL = "/v1/inspections/image";
type Ref = {
  artifact_id: string;
  artifact_type: string;
  version: number;
  checksum: { algorithm: string; value: string };
};
type Box = {
  x: number;
  y: number;
  width: number;
  height: number;
  frame: string;
  kind: string;
};
export type Observation = {
  event_type: string;
  schema_version: number;
  observation_id: string;
  context: { world_id: string };
  source_artifact: Ref;
  outcome: string;
  review_required: boolean;
  image_anomaly_score: number | null;
  confidence_calibration: string;
  data_quality: { status: string; flags: string[] };
  defects: {
    defect_id: string;
    class_label: string | null;
    class_confidence: number | null;
    anomaly_score: number | null;
    open_set_decision: string;
    localization: Box | null;
    mask_artifact: Ref | null;
  }[];
  pipeline_identity: {
    models: { model_package_id: string; model_version: string }[];
    preprocessing_version: string;
    threshold_policy_version: string;
  };
  inference: { completed_at: string };
};
function validRef(ref: Ref, type: string) {
  return (
    ref.artifact_type === type &&
    !!ref.artifact_id &&
    Number.isInteger(ref.version) &&
    ref.version > 0 &&
    ref.checksum.algorithm === "sha256" &&
    /^[0-9a-f]{64}$/.test(ref.checksum.value)
  );
}
function score(n: number | null, max = Infinity) {
  return n === null || (Number.isFinite(n) && n >= 0 && n <= max);
}
export function validate(o: Observation, world: string, id: string) {
  const p = o.pipeline_identity;
  if (
    o.event_type !== "vision.inspection-observation" ||
    o.schema_version !== 1 ||
    o.context.world_id !== world ||
    o.observation_id !== id ||
    !validRef(o.source_artifact, "inspection_image") ||
    !["DEFECT_CANDIDATES", "NO_DEFECT_CANDIDATES", "NOT_EVALUATED"].includes(
      o.outcome,
    ) ||
    typeof o.review_required !== "boolean" ||
    !Array.isArray(o.defects) ||
    (o.outcome === "DEFECT_CANDIDATES") !== o.defects.length > 0 ||
    !score(o.image_anomaly_score) ||
    !["CALIBRATED", "UNCALIBRATED"].includes(o.confidence_calibration) ||
    !["VALID", "INVALID_INPUT", "DEGRADED_INPUT"].includes(
      o.data_quality.status,
    ) ||
    !Array.isArray(o.data_quality.flags) ||
    !o.data_quality.flags.every((f) => typeof f === "string") ||
    !Number.isFinite(Date.parse(o.inference.completed_at)) ||
    !Array.isArray(p.models) ||
    !p.models.every(
      (m) =>
        typeof m.model_package_id === "string" &&
        typeof m.model_version === "string",
    ) ||
    typeof p.preprocessing_version !== "string" ||
    typeof p.threshold_policy_version !== "string" ||
    new Set(o.defects.map((d) => d.defect_id)).size !== o.defects.length
  )
    throw Error("Invalid observation");
  for (const d of o.defects) {
    const b = d.localization;
    if (
      typeof d.defect_id !== "string" ||
      !d.defect_id ||
      !score(d.class_confidence, 1) ||
      !score(d.anomaly_score) ||
      ![
        "KNOWN_CLASS",
        "KNOWN_CLASS_REVIEW_REQUIRED",
        "LOW_CONFIDENCE_REVIEW",
        "UNKNOWN_REVIEW_REQUIRED",
      ].includes(d.open_set_decision) ||
      (d.open_set_decision === "UNKNOWN_REVIEW_REQUIRED"
        ? d.class_label !== null
        : typeof d.class_label !== "string") ||
      (d.mask_artifact !== null &&
        !validRef(d.mask_artifact, "inspection_mask")) ||
      (b !== null &&
        (b.kind !== "BBOX" ||
          b.frame !== "IMAGE_NORMALIZED" ||
          ![b.x, b.y, b.width, b.height].every(Number.isFinite) ||
          b.x < 0 ||
          b.y < 0 ||
          b.width <= 0 ||
          b.height <= 0 ||
          b.x + b.width > 1.000001 ||
          b.y + b.height > 1.000001))
    )
      throw Error("Invalid candidate");
  }
  return o;
}
export function inspectionClient(
  world: string,
  id: string,
  signal: AbortSignal,
) {
  async function request(image: boolean, defect?: string) {
    const params = new URLSearchParams({ world_id: world, observation_id: id });
    if (defect) params.set("defect_id", defect);
    const url = (image ? IMAGE_URL : INSPECTION_URL) + "?" + params.toString();
    const res = await fetchWithDeadline(url, {
      credentials: "include",
      cache: "no-store",
      redirect: "error",
      signal,
    });
    if (!res.ok) throw Error("Inspection unavailable");
    return res;
  }
  return {
    async observation() {
      return validate(await (await request(false)).json(), world, id);
    },
    async bitmap(defect?: string) {
      const blob = await (await request(true, defect)).blob();
      if (blob.type !== "image/png") throw Error("Invalid image");
      return createImageBitmap(blob);
    },
  };
}
