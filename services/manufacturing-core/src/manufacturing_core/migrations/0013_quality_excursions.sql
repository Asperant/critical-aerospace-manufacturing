-- CHG-157: persist accepted quality decisions and their Core-derived targets.
CREATE TABLE core.quality_excursion (
    incident_id text PRIMARY KEY CHECK (incident_id ~ '\S'),
    producer_id text NOT NULL CHECK (producer_id ~ '\S'),
    source_event_id text NOT NULL CHECK (source_event_id ~ '\S'),
    source_revision text NOT NULL CHECK (source_revision ~ '\S'),
    idempotency_key text NOT NULL CHECK (idempotency_key ~ '\S'),
    world_id text NOT NULL CHECK (world_id ~ '\S'),
    simulation_run_id text NOT NULL CHECK (simulation_run_id ~ '\S'),
    branch_id text NOT NULL CHECK (branch_id ~ '\S'),
    base_revision text NOT NULL CHECK (base_revision ~ '\S'),
    source_digest text NOT NULL CHECK (source_digest ~ '^[0-9a-f]{64}$'),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (producer_id, source_event_id),
    UNIQUE (producer_id, idempotency_key)
);

CREATE TABLE core.quality_excursion_component (
    incident_id text NOT NULL REFERENCES core.quality_excursion(incident_id),
    position integer NOT NULL CHECK (position >= 0),
    component_id text NOT NULL REFERENCES core.serialized_component(id),
    component_revision text NOT NULL CHECK (component_revision ~ '\S'),
    lot_id text NOT NULL REFERENCES core.lot(id),
    lot_revision text NOT NULL CHECK (lot_revision ~ '\S'),
    order_id text NOT NULL REFERENCES core.production_order(id),
    order_revision text NOT NULL CHECK (order_revision ~ '\S'),
    PRIMARY KEY (incident_id, position),
    UNIQUE (incident_id, component_id)
);

CREATE FUNCTION core.reject_quality_excursion_mutation()
RETURNS trigger
LANGUAGE plpgsql
AS $$ BEGIN RAISE EXCEPTION 'quality excursion records are append-only'; END; $$;

CREATE TRIGGER quality_excursion_append_only
BEFORE UPDATE OR DELETE ON core.quality_excursion
FOR EACH ROW EXECUTE FUNCTION core.reject_quality_excursion_mutation();

CREATE TRIGGER quality_excursion_component_append_only
BEFORE UPDATE OR DELETE ON core.quality_excursion_component
FOR EACH ROW EXECUTE FUNCTION core.reject_quality_excursion_mutation();
