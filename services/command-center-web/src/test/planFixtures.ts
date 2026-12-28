import { readFileSync } from "node:fs";
import { join } from "node:path";

import type { RecoveryPlan } from "../contract/recoveryPlan.generated";

const contracts = join(
  import.meta.dirname,
  "../../../scheduler-service/contracts/v1",
);

function load(name: string): RecoveryPlan {
  return JSON.parse(
    readFileSync(join(contracts, name), "utf8"),
  ) as RecoveryPlan;
}

/** The Scheduler's published fixtures, so tests use the producer's real shapes. */
export const contractRecoveryPlan = () => load("recovery-plan.v1.json");
export const contractSelfReportedPlan = () =>
  load("recovery-plan.self-reported-valid.json");
