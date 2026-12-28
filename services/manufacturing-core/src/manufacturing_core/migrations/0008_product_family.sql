CREATE TABLE core.product_family (
    id text PRIMARY KEY CHECK (id ~ '\S'),
    revision text NOT NULL CHECK (revision ~ '\S')
);

ALTER TABLE core.production_order
    ADD COLUMN product_family_id text NULL
    REFERENCES core.product_family(id);
