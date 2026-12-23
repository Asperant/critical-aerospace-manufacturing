# CHG-155 — producer contract handoff

CHG-155’s approved design is an authenticated BFF-to-Automation initiation that admits the existing approval-gated workflow. The initiation boundary must bind an exact versioned proposal and its world, revision, and context. The BFF supplies a separately signed ActorContext derived from the authenticated session. Automation remains the receiver and authority/policy enforcement point. A `202` response means workflow admission only.

## Yavuz — Operations BFF and identity producer

- Publish the versioned BFF initiation request contract and exact response semantics.
- Define the exact Keycloak service capability, audience, and grant binding for the BFF caller. Preserve least privilege and provide runtime grant readback through the existing identity ownership process.
- Bind the signed ActorContext to the authenticated session and the exact world, run, branch, correlation, proposal, and revision fields required by the published receiver contract. Do not accept actor identity or roles from request body fields.
- Keep the BFF as an authenticated transport and projection boundary; it does not decide Automation policy or execute the protected action.

## Batu — Automation receiver and workflow owner

- Publish the versioned receiver contract, accepted capability/audience, ActorContext verification requirements, and deterministic error mapping.
- Verify exact proposal identity, world, current revision, context binding, freshness, and idempotency before starting the existing Temporal workflow.
- Preserve existing policy checks, human approval, no-self-approval, revalidation, execution authorization, and post-action effect verification.
- Define `202` as admitted to the approval-gated workflow; expose approval, execution, and verified effect states separately.

## Asrın — WP-EVT-002 consumer adapter

- Implement the BFF-to-Automation adapter only after both owner-produced contracts are published and their fields are exact and mutually compatible.
- Add contract compatibility, authenticated integration, replay, actor-binding, stale-revision, denied-capability, and workflow-admission tests.
- Keep the current component-only evidence boundary until the authenticated transport and runtime grants are exercised in an integrated environment.

## Handoff state

The design decision is recorded in `09_change/CHG-155.yaml`. Producer contracts, runtime grant evidence, and end-to-end acceptance are not claimed by this handoff. This document does not assign or edit another owner’s implementation branch, identity grant, or Plane assignment.
