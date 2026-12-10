/* GENERATED from services/scheduler-service/contracts/v1/recovery-plan.v1.schema.json by scripts/generate-contract-types.mjs.
 * Do not edit; run `npm run contract:generate`. */

export type Id = string;
export type Utc = string;
export type NullableId = string | null;
export type Count = number;
export type Text = string;
export type Number = number;

/**
 * A PLAN: a proposal bound to one world and one source snapshot. It carries no approval, activation or execution authority, and validation_result is the producer's unattested report.
 */
export interface RecoveryPlan {
  contract_version: "scheduler.recovery-plan.v1";
  recovery_plan_id: Id;
  incident_id: Id;
  world_id: Id;
  source_snapshot: {
    snapshot_revision: Id;
    generated_at: Utc;
  };
  base_schedule_version: NullableId;
  generated_at: Utc;
  valid_until: Utc;
  generation: {
    kind: "DEVELOPMENT_FIXTURE" | "GENERATOR_OUTPUT";
    generator_id: Id;
    generator_version: Id;
  };
  affected_material: {
    lot_id: Id;
    lot_revision: Id;
    route_id: Id;
    visit_id: Id;
    position: Count;
  }[];
  affected_equipment: {
    equipment_id: Id;
    equipment_revision: Id;
  }[];
  assumptions: {
    assumption_id: Id;
    statement: Text;
  }[];
  objective_profile: {
    profile_id: Id;
    profile_version: Id;
    method: Id;
    /**
     * @minItems 1
     */
    terms: [
      {
        metric: Id;
        unit: Id;
        direction: "MINIMIZE" | "MAXIMIZE";
        weight: number;
      },
      ...{
        metric: Id;
        unit: Id;
        direction: "MINIMIZE" | "MAXIMIZE";
        weight: number;
      }[]
    ];
  };
  /**
   * @minItems 1
   */
  candidate_schedules: [Candidate, ...Candidate[]];
  recommended_candidate_id: Id;
  comparison: {
    status: "COMPUTED" | "NOT_COMPUTED";
    ranking: Id[];
  };
  rationale: {
    status: "NOT_AVAILABLE" | "TRACE_DERIVED";
    summary: Text | null;
    trace_refs: Id[];
  };
  content_digest: string;
}
export interface Candidate {
  candidate_id: Id;
  algorithm: {
    algorithm_id: Id;
    algorithm_version: Id;
  };
  horizon: {
    start_at: Utc;
    end_at: Utc;
  };
  assignments: Assignment[];
  solve: {
    status: "NOT_RUN" | "OPTIMAL" | "FEASIBLE" | "INFEASIBLE" | "TIMEOUT" | "ERROR";
    wall_time_ms: number | null;
  };
  predicted_objectives: {
    metric: Id;
    unit: Id;
    status: "COMPUTED" | "NOT_COMPUTED";
    value: Number | null;
  }[];
  stability: {
    status: "COMPUTED" | "NOT_COMPUTED";
    moved_assignment_count: Count | null;
  };
  counterfactual: {
    status: "NOT_RUN" | "AVAILABLE";
    result_ref: NullableId;
    counterfactual_world_id: NullableId;
  };
  validation_result: {
    status: "NOT_RUN" | "REPORTED_VALID" | "REPORTED_INVALID";
    validator: null | {
      validator_id: Id;
      validator_version: Id;
    };
    result_ref: NullableId;
    violation_refs: Id[];
    bound_to: null | {
      world_id: Id;
      snapshot_revision: Id;
      candidate_id: Id;
    };
  };
}
export interface Assignment {
  assignment_id: Id;
  lot_id: Id;
  lot_revision: Id;
  route_id: Id;
  visit_id: Id;
  equipment_id: Id;
  equipment_revision: Id;
  start_at: Utc;
  end_at: Utc;
  batch_id: NullableId;
}
