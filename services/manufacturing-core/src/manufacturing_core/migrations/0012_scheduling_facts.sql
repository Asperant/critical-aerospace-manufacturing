-- WP-TWIN-003 / CHG-100 source implementation: Core-owned order schedule facts.
-- Nullable values preserve legacy rows without asserting guessed values; the
-- SchedulingSnapshot producer rejects an order until both are populated.
ALTER TABLE core.production_order
    ADD COLUMN priority integer CHECK (priority IS NULL OR priority >= 0),
    ADD COLUMN due_at timestamptz;
