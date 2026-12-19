-- WP-CORE-005: allow the new committed release fact in the existing outbox.
ALTER TABLE core.outbox DROP CONSTRAINT outbox_event_type_check;
ALTER TABLE core.outbox ADD CONSTRAINT outbox_event_type_check
    CHECK (event_type IN (
        'production.lot-held',
        'production.lot-dispatch-authorized',
        'planning.schedule-activated',
        'planning.schedule-invalidated',
        'production.material-hold-released'
    ));
ALTER TABLE core.outbox DROP CONSTRAINT outbox_check;
ALTER TABLE core.outbox ADD CONSTRAINT outbox_check
    CHECK (
        (event_type = 'production.lot-held'
            AND payload ->> 'lot_id' = aggregate_id
            AND payload ->> 'event_type' = event_type
            AND payload ->> 'schema_version' = schema_version::text
            AND payload ->> 'aggregate_version' = aggregate_version::text)
        OR
        (event_type = 'production.lot-dispatch-authorized'
            AND payload ->> 'lot_id' = aggregate_id
            AND payload ->> 'event_type' = event_type
            AND schema_version = 1
            AND payload ->> 'schema_version' = '1'
            AND payload ->> 'aggregate_version' = aggregate_version::text)
        OR
        (event_type IN ('planning.schedule-activated', 'planning.schedule-invalidated')
            AND payload ->> 'schedule_id' = aggregate_id
            AND payload ->> 'event_type' = event_type
            AND schema_version = 1
            AND payload ->> 'schema_version' = '1'
            AND payload ->> 'aggregate_version' = aggregate_version::text)
        OR
        (event_type = 'production.material-hold-released'
            AND payload ->> 'lot_id' = aggregate_id
            AND payload ->> 'event_type' = event_type
            AND schema_version = 1
            AND payload ->> 'schema_version' = '1'
            AND payload ->> 'aggregate_type' = 'Lot'
            AND payload ->> 'aggregate_id' = aggregate_id
            AND payload ->> 'aggregate_version' = aggregate_version::text
            AND payload ->> 'hold_id' IS NOT NULL
            AND payload ->> 'target_material_scope' = 'LOT'
            AND payload ->> 'released_by_command_id' = causation_id)
    );
