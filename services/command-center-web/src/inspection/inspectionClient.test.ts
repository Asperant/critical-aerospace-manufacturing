import { readFileSync } from "node:fs";
import { join } from "node:path";
import { it, expect } from "vitest";
import { validate, type Observation } from "./inspectionClient";

function fixture(name = "defect-candidates"): Observation {
  return JSON.parse(
    readFileSync(
      join(
        import.meta.dirname,
        "../../../vision-service/contracts/v1",
        "inspection-observation." + name + ".json",
      ),
      "utf8",
    ),
  );
}
it.each([
  "defect-candidates",
  "no-defect-candidates",
  "not-evaluated",
  "degraded-input",
])("preserves the Vision %s outcome", (name) => {
  const o = fixture(name);
  expect(validate(o, o.context.world_id, o.observation_id)).toEqual(o);
});
it("rejects scope, coordinates, confidence and artifact mismatches", () => {
  const o = fixture();
  const id = o.observation_id,
    world = o.context.world_id;
  expect(() => validate(o, world, "other")).toThrow();
  expect(() => validate(o, "other", id)).toThrow();
  const defect = o.defects[0]!;
  for (const invalid of [
    { localization: { ...defect.localization!, width: 2 } },
    { class_confidence: 1.1 },
    { mask_artifact: o.source_artifact },
    { open_set_decision: "UNKNOWN_REVIEW_REQUIRED" },
  ]) {
    expect(() =>
      validate({ ...o, defects: [{ ...defect, ...invalid }] }, world, id),
    ).toThrow();
  }
});
