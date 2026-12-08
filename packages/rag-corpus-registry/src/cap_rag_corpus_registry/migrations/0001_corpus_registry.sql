-- WP-RAG-001: canonical corpus metadata only. Raw document bytes remain
-- ArtifactReference objects and Qdrant/lexical indices remain rebuildable.
CREATE SCHEMA rag AUTHORIZATION CURRENT_USER;
REVOKE ALL ON SCHEMA rag FROM PUBLIC;

CREATE TABLE rag.schema_migration (
    version text PRIMARY KEY,
    sha256 text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    runtime_role text NOT NULL
);

CREATE TABLE rag.knowledge_source (
    source_id text PRIMARY KEY CHECK (length(btrim(source_id)) > 0),
    family text NOT NULL CHECK (family IN (
        'PROCESS_DOCUMENTATION', 'EQUIPMENT_MANUALS', 'MAINTENANCE_PROCEDURES',
        'QUALITY_PROCEDURES', 'OPERATIONAL_RUNBOOKS', 'HISTORICAL_INCIDENTS',
        'GOVERNANCE_POLICY_DOCUMENTATION', 'PLATFORM_INTERNAL_DOCUMENTATION')),
    origin text NOT NULL CHECK (origin IN (
        'INTERNAL_SYNTHETIC', 'PUBLIC_REFERENCE', 'PROJECT_DOCUMENTATION',
        'GENERATED_RUNBOOK', 'VENDOR_STYLE_SIMULATED')),
    authority_class text NOT NULL CHECK (authority_class IN (
        'AUTHORITATIVE_POLICY', 'AUTHORITATIVE_PROCEDURE', 'REFERENCE_MANUAL',
        'INTERNAL_RUNBOOK', 'HISTORICAL_RECORD', 'INFORMATIVE_REFERENCE')),
    current_rights_review_id text,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE rag.source_rights_review (
    review_id text PRIMARY KEY CHECK (review_id ~ '^sr_[0-9a-f]{64}$'),
    source_id text NOT NULL REFERENCES rag.knowledge_source(source_id),
    status text NOT NULL CHECK (status IN ('PENDING', 'APPROVED', 'PROHIBITED')),
    license_identifier text,
    terms_reference text,
    evidence_reference text,
    reviewed_by text,
    reviewed_at timestamptz,
    recorded_at timestamptz NOT NULL DEFAULT now(),
    CHECK (status <> 'APPROVED' OR
        ((license_identifier IS NOT NULL AND length(btrim(license_identifier)) > 0) OR
         (terms_reference IS NOT NULL AND length(btrim(terms_reference)) > 0))),
    CHECK (status <> 'APPROVED' OR
        (length(btrim(coalesce(evidence_reference, ''))) > 0 AND
         length(btrim(coalesce(reviewed_by, ''))) > 0 AND reviewed_at IS NOT NULL))
);
ALTER TABLE rag.knowledge_source
    ADD CONSTRAINT knowledge_source_current_rights_fk
    FOREIGN KEY (current_rights_review_id)
    REFERENCES rag.source_rights_review(review_id)
    DEFERRABLE INITIALLY DEFERRED;

CREATE TABLE rag.document (
    document_id text PRIMARY KEY CHECK (length(btrim(document_id)) > 0),
    source_id text NOT NULL REFERENCES rag.knowledge_source(source_id),
    title text NOT NULL CHECK (length(btrim(title)) > 0),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE rag.document_version (
    document_version_id text PRIMARY KEY CHECK (document_version_id ~ '^dv_[0-9a-f]{64}$'),
    document_id text NOT NULL REFERENCES rag.document(document_id),
    version text NOT NULL CHECK (length(btrim(version)) > 0),
    title text NOT NULL CHECK (length(btrim(title)) > 0),
    source_id text NOT NULL REFERENCES rag.knowledge_source(source_id),
    source_family text NOT NULL,
    source_origin text NOT NULL,
    authority_class text NOT NULL,
    rights_review_id text NOT NULL REFERENCES rag.source_rights_review(review_id),
    rights_status text NOT NULL CHECK (rights_status = 'APPROVED'),
    license_identifier text,
    terms_reference text,
    rights_evidence_reference text NOT NULL CHECK (length(btrim(rights_evidence_reference)) > 0),
    rights_reviewed_by text NOT NULL CHECK (length(btrim(rights_reviewed_by)) > 0),
    rights_reviewed_at timestamptz NOT NULL,
    effective_from timestamptz NOT NULL,
    effective_to timestamptz,
    lifecycle text NOT NULL CHECK (lifecycle IN ('DRAFT', 'REVIEWED', 'ACTIVE', 'SUPERSEDED', 'RETIRED')),
    lifecycle_event_seq bigint NOT NULL DEFAULT 0 CHECK (lifecycle_event_seq >= 0),
    language text NOT NULL CHECK (length(btrim(language)) > 0),
    content_sha256 text NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
    ingested_at timestamptz NOT NULL,
    raw_artifact_reference text NOT NULL CHECK (length(btrim(raw_artifact_reference)) > 0),
    parser_version text NOT NULL CHECK (length(btrim(parser_version)) > 0),
    normalizer_version text NOT NULL CHECK (length(btrim(normalizer_version)) > 0),
    chunk_policy_version text NOT NULL CHECK (length(btrim(chunk_policy_version)) > 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (document_id, version),
    CHECK (effective_to IS NULL OR effective_to > effective_from)
);

CREATE TABLE rag.knowledge_chunk (
    chunk_id text PRIMARY KEY CHECK (chunk_id ~ '^kc_[0-9a-f]{64}$'),
    document_version_id text NOT NULL REFERENCES rag.document_version(document_version_id),
    section_path jsonb NOT NULL CHECK (jsonb_typeof(section_path) = 'array' AND jsonb_array_length(section_path) > 0),
    ordinal integer NOT NULL CHECK (ordinal >= 0),
    identity_occurrence integer NOT NULL CHECK (identity_occurrence >= 0),
    content text NOT NULL CHECK (length(btrim(content)) > 0),
    content_sha256 text NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
    source_location text,
    chunk_policy_version text NOT NULL CHECK (length(btrim(chunk_policy_version)) > 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (document_version_id, ordinal),
    UNIQUE (document_version_id, section_path, content_sha256, identity_occurrence)
);

CREATE TABLE rag.document_lifecycle_transition (
    source text NOT NULL,
    target text NOT NULL,
    PRIMARY KEY (source, target)
);
INSERT INTO rag.document_lifecycle_transition (source, target) VALUES
    ('DRAFT', 'REVIEWED'), ('DRAFT', 'RETIRED'),
    ('REVIEWED', 'ACTIVE'), ('REVIEWED', 'RETIRED'),
    ('ACTIVE', 'SUPERSEDED'), ('ACTIVE', 'RETIRED'),
    ('SUPERSEDED', 'RETIRED');

CREATE TABLE rag.document_lifecycle_event (
    document_version_id text NOT NULL REFERENCES rag.document_version(document_version_id),
    event_seq bigint NOT NULL CHECK (event_seq > 0),
    source_status text NOT NULL,
    target_status text NOT NULL,
    actor text NOT NULL CHECK (length(btrim(actor)) > 0),
    evidence_reference text NOT NULL CHECK (length(btrim(evidence_reference)) > 0),
    occurred_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (document_version_id, event_seq),
    FOREIGN KEY (source_status, target_status)
        REFERENCES rag.document_lifecycle_transition(source, target)
);

CREATE TABLE rag.corpus_version (
    corpus_version_id text PRIMARY KEY CHECK (corpus_version_id ~ '^cv_[0-9a-f]{64}$'),
    content_sha256 text NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
    created_at timestamptz NOT NULL,
    created_by text NOT NULL CHECK (length(btrim(created_by)) > 0)
);
CREATE TABLE rag.corpus_version_member (
    corpus_version_id text NOT NULL REFERENCES rag.corpus_version(corpus_version_id),
    document_version_id text NOT NULL REFERENCES rag.document_version(document_version_id),
    PRIMARY KEY (corpus_version_id, document_version_id)
);

CREATE FUNCTION rag.guard_source() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, rag AS $$
DECLARE
    next_source_id text;
    next_reviewed_at timestamptz;
    prior_reviewed_at timestamptz;
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.current_rights_review_id IS NOT NULL THEN
            RAISE EXCEPTION 'new KnowledgeSource starts without a rights review' USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    IF (NEW.source_id, NEW.family, NEW.origin, NEW.authority_class, NEW.created_at)
       IS DISTINCT FROM
       (OLD.source_id, OLD.family, OLD.origin, OLD.authority_class, OLD.created_at) THEN
        RAISE EXCEPTION 'KnowledgeSource identity and authority metadata are immutable' USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.current_rights_review_id IS DISTINCT FROM OLD.current_rights_review_id THEN
        SELECT source_id, reviewed_at INTO next_source_id, next_reviewed_at
        FROM rag.source_rights_review WHERE review_id = NEW.current_rights_review_id;
        IF next_source_id IS DISTINCT FROM OLD.source_id THEN
            RAISE EXCEPTION 'current rights review must belong to the same source' USING ERRCODE = 'check_violation';
        END IF;
        IF OLD.current_rights_review_id IS NOT NULL THEN
            SELECT reviewed_at INTO prior_reviewed_at FROM rag.source_rights_review
            WHERE review_id = OLD.current_rights_review_id;
            IF next_reviewed_at IS NULL OR prior_reviewed_at IS NULL OR next_reviewed_at <= prior_reviewed_at THEN
                RAISE EXCEPTION 'source rights reviews must advance monotonically' USING ERRCODE = 'check_violation';
            END IF;
        END IF;
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER knowledge_source_guard
    BEFORE INSERT OR UPDATE ON rag.knowledge_source
    FOR EACH ROW EXECUTE FUNCTION rag.guard_source();

CREATE FUNCTION rag.reject_mutation() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    RAISE EXCEPTION '% rows are append-only', TG_TABLE_NAME USING ERRCODE = 'check_violation';
END
$$;
CREATE TRIGGER source_rights_review_append_only
    BEFORE UPDATE OR DELETE ON rag.source_rights_review
    FOR EACH ROW EXECUTE FUNCTION rag.reject_mutation();
CREATE TRIGGER document_lifecycle_event_append_only
    BEFORE UPDATE OR DELETE ON rag.document_lifecycle_event
    FOR EACH ROW EXECUTE FUNCTION rag.reject_mutation();
CREATE TRIGGER corpus_version_append_only
    BEFORE UPDATE OR DELETE ON rag.corpus_version
    FOR EACH ROW EXECUTE FUNCTION rag.reject_mutation();
CREATE TRIGGER corpus_version_member_append_only
    BEFORE UPDATE OR DELETE ON rag.corpus_version_member
    FOR EACH ROW EXECUTE FUNCTION rag.reject_mutation();

CREATE FUNCTION rag.guard_document_version() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, rag AS $$
DECLARE
    linked_source text;
    current_review text;
    source_family text;
    source_origin text;
    source_authority text;
    current_rights_status text;
    review_license text;
    review_terms text;
    review_evidence text;
    review_actor text;
    review_timestamp timestamptz;
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.lifecycle <> 'DRAFT' OR NEW.lifecycle_event_seq <> 0 THEN
            RAISE EXCEPTION 'new DocumentVersion starts DRAFT' USING ERRCODE = 'check_violation';
        END IF;
        SELECT d.source_id, s.current_rights_review_id, s.family, s.origin, s.authority_class
          INTO linked_source, current_review, source_family, source_origin, source_authority
          FROM rag.document d JOIN rag.knowledge_source s USING (source_id)
         WHERE d.document_id = NEW.document_id;
        SELECT status, license_identifier, terms_reference, evidence_reference,
               reviewed_by, reviewed_at
          INTO current_rights_status, review_license, review_terms, review_evidence,
               review_actor, review_timestamp
          FROM rag.source_rights_review
         WHERE review_id = NEW.rights_review_id AND source_id = NEW.source_id;
        IF linked_source IS DISTINCT FROM NEW.source_id
           OR current_review IS DISTINCT FROM NEW.rights_review_id
           OR source_family IS DISTINCT FROM NEW.source_family
           OR source_origin IS DISTINCT FROM NEW.source_origin
           OR source_authority IS DISTINCT FROM NEW.authority_class
           OR current_rights_status IS DISTINCT FROM 'APPROVED'
           OR review_license IS DISTINCT FROM NEW.license_identifier
           OR review_terms IS DISTINCT FROM NEW.terms_reference
           OR review_evidence IS DISTINCT FROM NEW.rights_evidence_reference
           OR review_actor IS DISTINCT FROM NEW.rights_reviewed_by
           OR review_timestamp IS DISTINCT FROM NEW.rights_reviewed_at
           OR NEW.rights_status <> 'APPROVED' THEN
            RAISE EXCEPTION 'DocumentVersion requires the current approved source rights review' USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    IF (to_jsonb(NEW) - ARRAY['lifecycle', 'lifecycle_event_seq'])
       IS DISTINCT FROM
       (to_jsonb(OLD) - ARRAY['lifecycle', 'lifecycle_event_seq']) THEN
        RAISE EXCEPTION 'DocumentVersion identity, content and provenance are immutable' USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.lifecycle IS NOT DISTINCT FROM OLD.lifecycle THEN
        IF NEW.lifecycle_event_seq IS DISTINCT FROM OLD.lifecycle_event_seq THEN
            RAISE EXCEPTION 'lifecycle event sequence changes with status' USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.lifecycle_event_seq <> OLD.lifecycle_event_seq + 1
       OR NOT EXISTS (
           SELECT 1 FROM rag.document_lifecycle_transition t
           WHERE t.source = OLD.lifecycle AND t.target = NEW.lifecycle
       ) THEN
        RAISE EXCEPTION 'document lifecycle transition is not allowed or lacks an event' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER document_version_guard
    BEFORE INSERT OR UPDATE ON rag.document_version
    FOR EACH ROW EXECUTE FUNCTION rag.guard_document_version();

CREATE FUNCTION rag.transition_document_version(
    p_document_version_id text,
    p_expected_status text,
    p_target_status text,
    p_actor text,
    p_evidence_reference text
) RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, rag AS $$
DECLARE
    current_status text;
    next_seq bigint;
BEGIN
    IF length(btrim(p_actor)) = 0 OR length(btrim(p_evidence_reference)) = 0 THEN
        RAISE EXCEPTION 'lifecycle transitions require actor and evidence' USING ERRCODE = 'check_violation';
    END IF;
    SELECT lifecycle, lifecycle_event_seq + 1 INTO current_status, next_seq
      FROM rag.document_version WHERE document_version_id = p_document_version_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'DocumentVersion does not exist' USING ERRCODE = 'no_data_found';
    END IF;
    IF current_status IS DISTINCT FROM p_expected_status THEN
        RETURN NULL;
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM rag.document_lifecycle_transition
        WHERE source = p_expected_status AND target = p_target_status
    ) THEN
        RAISE EXCEPTION 'document lifecycle transition % -> % is not allowed', p_expected_status, p_target_status USING ERRCODE = 'check_violation';
    END IF;
    INSERT INTO rag.document_lifecycle_event (
        document_version_id, event_seq, source_status, target_status, actor, evidence_reference
    ) VALUES (
        p_document_version_id, next_seq, p_expected_status, p_target_status, p_actor, p_evidence_reference
    );
    UPDATE rag.document_version SET lifecycle = p_target_status, lifecycle_event_seq = next_seq
     WHERE document_version_id = p_document_version_id;
    RETURN next_seq;
END
$$;
REVOKE ALL ON FUNCTION rag.transition_document_version(text, text, text, text, text) FROM PUBLIC;

CREATE FUNCTION rag.create_corpus_version(
    p_corpus_version_id text,
    p_content_sha256 text,
    p_created_at timestamptz,
    p_created_by text,
    p_document_version_ids text[]
) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, rag AS $$
DECLARE
    sorted_ids text[];
    existing_sha text;
    existing_ids text[];
    eligible_count bigint;
BEGIN
    IF cardinality(p_document_version_ids) IS NULL OR cardinality(p_document_version_ids) = 0
       OR length(btrim(p_created_by)) = 0 THEN
        RAISE EXCEPTION 'CorpusVersion requires members and creator' USING ERRCODE = 'check_violation';
    END IF;
    SELECT array_agg(member_id ORDER BY member_id) INTO sorted_ids
      FROM unnest(p_document_version_ids) AS members(member_id);
    IF sorted_ids IS DISTINCT FROM p_document_version_ids
       OR cardinality(ARRAY(
           SELECT DISTINCT member_id FROM unnest(p_document_version_ids) AS members(member_id)
       )) <> cardinality(p_document_version_ids) THEN
        RAISE EXCEPTION 'CorpusVersion membership must be a sorted set' USING ERRCODE = 'check_violation';
    END IF;
    SELECT count(*) INTO eligible_count
      FROM rag.document_version dv
      JOIN rag.knowledge_source s USING (source_id)
      JOIN rag.source_rights_review r ON r.review_id = dv.rights_review_id AND r.source_id = dv.source_id
     WHERE dv.document_version_id = ANY (p_document_version_ids)
       AND dv.lifecycle IN ('REVIEWED', 'ACTIVE', 'SUPERSEDED')
       AND dv.rights_status = 'APPROVED'
       AND s.current_rights_review_id = dv.rights_review_id
       AND r.status = 'APPROVED';
    IF eligible_count <> cardinality(p_document_version_ids) THEN
        RAISE EXCEPTION 'CorpusVersion contains missing, unreviewed or ineligible documents' USING ERRCODE = 'check_violation';
    END IF;
    SELECT content_sha256 INTO existing_sha FROM rag.corpus_version
     WHERE corpus_version_id = p_corpus_version_id;
    IF FOUND THEN
        SELECT array_agg(document_version_id ORDER BY document_version_id) INTO existing_ids
          FROM rag.corpus_version_member WHERE corpus_version_id = p_corpus_version_id;
        IF existing_sha <> p_content_sha256 OR existing_ids IS DISTINCT FROM p_document_version_ids THEN
            RAISE EXCEPTION 'CorpusVersion identity is already bound to different metadata' USING ERRCODE = 'unique_violation';
        END IF;
        RETURN false;
    END IF;
    INSERT INTO rag.corpus_version (corpus_version_id, content_sha256, created_at, created_by)
    VALUES (p_corpus_version_id, p_content_sha256, p_created_at, p_created_by);
    INSERT INTO rag.corpus_version_member (corpus_version_id, document_version_id)
    SELECT p_corpus_version_id, member_id
      FROM unnest(p_document_version_ids) AS members(member_id);
    RETURN true;
END
$$;
REVOKE ALL ON FUNCTION rag.create_corpus_version(text, text, timestamptz, text, text[]) FROM PUBLIC;
