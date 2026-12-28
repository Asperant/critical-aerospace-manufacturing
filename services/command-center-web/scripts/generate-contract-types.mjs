// Generates src/contract/*.ts from the published JSON Schemas the browser consumes
// (operations-bff, and the Scheduler RecoveryPlan, whose declared consumers include
// the Command Center) so it never hand-duplicates contract types. `--check` fails on drift.
import { readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { compile } from "json-schema-to-typescript";

const here = import.meta.dirname;
const contracts = path.resolve(here, "../../operations-bff/contracts/v1");
const target = path.resolve(here, "../src/contract/generated.ts");
const recoveryPlanSchema = path.resolve(
  here,
  "../../scheduler-service/contracts/v1/recovery-plan.v1.schema.json",
);
const recoveryPlanTarget = path.resolve(
  here,
  "../src/contract/recoveryPlan.generated.ts",
);
const base = "https://contracts.cap.invalid/operations-bff/v1/";

const root = {
  $id: `${base}frontend-types.schema.json`,
  title: "ContractRoot",
  type: "object",
  additionalProperties: false,
  properties: {},
  $defs: {
    SessionResponse: { $ref: "session.schema.json" },
    ErrorEnvelope: { $ref: "common.schema.json#/$defs/ErrorEnvelope" },
    ManufacturingOverviewResponse: { $ref: "overview-query.schema.json" },
    FacilityStateResponse: { $ref: "facility-state.schema.json" },
    ApprovalsQueryResponse: { $ref: "approvals-query.schema.json" },
    ApprovalDetailResponse: { $ref: "approval-detail.schema.json" },
    ApprovalDecisionRequest: { $ref: "approval-decision.schema.json" },
    ApprovalDecisionReceipt: { $ref: "approval-decision-receipt.schema.json" },
    DiagnosticsResponse: { $ref: "diagnostics.schema.json" },
  },
};

// The contract $ids point at a reserved .invalid host; resolve them from disk.
const local = {
  order: 1,
  canRead: (file) => file.url.startsWith(base),
  read: (file) =>
    readFileSync(
      path.join(contracts, path.basename(new URL(file.url).pathname)),
      "utf8",
    ),
};

const output = await compile(root, "ContractRoot", {
  cwd: contracts,
  unreachableDefinitions: true,
  additionalProperties: false,
  declareExternallyReferenced: true,
  bannerComment:
    "/* GENERATED from services/operations-bff/contracts/v1 by scripts/generate-contract-types.mjs.\n * Do not edit; run `npm run contract:generate`. */",
  $refOptions: { resolve: { http: false, local } },
});

const recoveryPlan = await compile(
  {
    ...JSON.parse(readFileSync(recoveryPlanSchema, "utf8")),
    title: "RecoveryPlan",
  },
  "RecoveryPlan",
  {
    additionalProperties: false,
    bannerComment:
      "/* GENERATED from services/scheduler-service/contracts/v1/recovery-plan.v1.schema.json by scripts/generate-contract-types.mjs.\n * Do not edit; run `npm run contract:generate`. */",
  },
);

for (const [file, text] of [
  [target, output],
  [recoveryPlanTarget, recoveryPlan],
]) {
  const name = path.relative(path.resolve(here, ".."), file);
  if (!process.argv.includes("--check")) {
    writeFileSync(file, text);
    console.log(`wrote ${name}`);
  } else if (readFileSync(file, "utf8") !== text) {
    console.error(`${name} is out of date; run \`npm run contract:generate\`.`);
    process.exit(1);
  }
}
if (process.argv.includes("--check"))
  console.log("contract types are up to date");
