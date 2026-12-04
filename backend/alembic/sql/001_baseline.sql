-- =====================================================================
-- THREX baseline schema (001)
-- PostgreSQL 16+.  Implements domain-model.md v0.2 and ADR-003..012,
-- plus the changes approved in database-schema.md section 9 (ADR-013, ADR-014).
--
-- Conventions
--   * text + CHECK instead of native enums (cheap to evolve in Alembic).
--   * UUID primary keys (gen_random_uuid(), built in since PG 13).
--   * Append-only tables are protected by triggers, not only by the app.
--   * Cross-table invariants that a CHECK cannot express are triggers.
--   * Run with:  psql -v ON_ERROR_STOP=1 -1 -f 001_baseline.sql
-- =====================================================================

CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- ---------------------------------------------------------------------
-- 1. Generic guard functions
-- ---------------------------------------------------------------------

CREATE FUNCTION threx_forbid_delete() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'THREX: rows in % are never deleted', TG_TABLE_NAME
    USING ERRCODE = 'integrity_constraint_violation';
END $$;

-- Usage: EXECUTE FUNCTION threx_forbid_update_except('col1','col2')
-- Any change to a column not listed is rejected.
CREATE FUNCTION threx_forbid_update_except() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
  allowed text[] := COALESCE(TG_ARGV, ARRAY[]::text[]);
BEGIN
  IF (to_jsonb(NEW) - allowed) IS DISTINCT FROM (to_jsonb(OLD) - allowed) THEN
    RAISE EXCEPTION 'THREX: % is append-only; only (%) may change',
      TG_TABLE_NAME, array_to_string(allowed, ', ')
      USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  RETURN NEW;
END $$;

-- Locator validation (domain-model.md section 6).
CREATE FUNCTION threx_valid_locator(l jsonb) RETURNS boolean
LANGUAGE sql IMMUTABLE AS $$
  SELECT jsonb_typeof(l) = 'object' AND
  CASE l->>'type'
    WHEN 'record' THEN l = '{"type":"record"}'::jsonb
    WHEN 'csv_row' THEN
      CASE WHEN jsonb_typeof(l->'row') = 'number' AND (l->>'row') ~ '^[1-9][0-9]*$'
           THEN (NOT (l ? 'column') OR jsonb_typeof(l->'column') = 'string')
                AND (l - 'type' - 'row' - 'column') = '{}'::jsonb
           ELSE false END
    WHEN 'json_path' THEN
      CASE WHEN jsonb_typeof(l->'path') = 'string' AND (l->>'path') LIKE '$%'
           THEN (l - 'type' - 'path') = '{}'::jsonb
           ELSE false END
    WHEN 'text_span' THEN
      CASE WHEN jsonb_typeof(l->'start') = 'number' AND jsonb_typeof(l->'end') = 'number'
                AND (l->>'start') ~ '^[0-9]+$' AND (l->>'end') ~ '^[0-9]+$'
           THEN (l->>'start')::bigint < (l->>'end')::bigint
                AND (NOT (l ? 'page')
                     OR (jsonb_typeof(l->'page') = 'number' AND (l->>'page') ~ '^[1-9][0-9]*$'))
                AND (l - 'type' - 'start' - 'end' - 'page') = '{}'::jsonb
           ELSE false END
    ELSE false
  END
$$;

CREATE FUNCTION threx_json_matches_type(v jsonb, t text) RETURNS boolean
LANGUAGE sql IMMUTABLE AS $$
  SELECT CASE t
    WHEN 'string'  THEN jsonb_typeof(v) = 'string'
    WHEN 'number'  THEN jsonb_typeof(v) = 'number'
    WHEN 'boolean' THEN jsonb_typeof(v) = 'boolean'
    WHEN 'date'    THEN jsonb_typeof(v) = 'string'
                        AND (v #>> '{}') ~ '^\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$'
    WHEN 'json'    THEN true
    ELSE false
  END
$$;

-- ---------------------------------------------------------------------
-- 2. identity
-- ---------------------------------------------------------------------

CREATE TABLE actor (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name       text NOT NULL UNIQUE CHECK (length(btrim(name)) > 0),
  kind       text NOT NULL CHECK (kind IN ('user','system','service')),
  role       text NOT NULL CHECK (role IN ('viewer','analyst','admin')),
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE FUNCTION threx_actor_kind(p_id uuid) RETURNS text
LANGUAGE sql STABLE AS $$ SELECT kind FROM actor WHERE id = p_id $$;

-- ---------------------------------------------------------------------
-- 3. sources, artifacts, ingestion
-- ---------------------------------------------------------------------

CREATE TABLE source (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name          text NOT NULL UNIQUE CHECK (length(btrim(name)) > 0),
  source_type   text NOT NULL CHECK (length(btrim(source_type)) > 0),
  configuration jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(configuration) = 'object'),
  created_at    timestamptz NOT NULL DEFAULT now(),
  created_by    uuid NOT NULL REFERENCES actor(id)
);

CREATE TABLE artifact (
  id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  source_id         uuid NOT NULL REFERENCES source(id),
  filename          text NOT NULL,
  media_type        text NOT NULL,
  size_bytes        bigint NOT NULL CHECK (size_bytes >= 0),
  sha256            text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
  storage_uri       text NOT NULL,
  extraction_status text NOT NULL DEFAULT 'pending'
                    CHECK (extraction_status IN ('pending','done','failed','not_applicable')),
  ingested_at       timestamptz NOT NULL DEFAULT now(),
  created_by        uuid NOT NULL REFERENCES actor(id),
  UNIQUE (source_id, sha256)
);
CREATE TRIGGER artifact_append_only BEFORE UPDATE ON artifact
  FOR EACH ROW EXECUTE FUNCTION threx_forbid_update_except('extraction_status');
CREATE TRIGGER artifact_no_delete BEFORE DELETE ON artifact
  FOR EACH ROW EXECUTE FUNCTION threx_forbid_delete();

CREATE TABLE ingestion_run (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  source_id   uuid NOT NULL REFERENCES source(id),
  started_at  timestamptz NOT NULL DEFAULT now(),
  finished_at timestamptz,
  status      text NOT NULL DEFAULT 'running'
              CHECK (status IN ('running','succeeded','failed','partial')),
  stats       jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(stats) = 'object'),
  started_by  uuid NOT NULL REFERENCES actor(id),
  CHECK ((status = 'running') = (finished_at IS NULL)),
  CHECK (finished_at IS NULL OR finished_at >= started_at)
);
CREATE INDEX ingestion_run_source_idx ON ingestion_run (source_id, started_at DESC);
CREATE TRIGGER ingestion_run_no_delete BEFORE DELETE ON ingestion_run
  FOR EACH ROW EXECUTE FUNCTION threx_forbid_delete();

-- ---------------------------------------------------------------------
-- 4. observations and evidence
-- ---------------------------------------------------------------------

CREATE TABLE observation (
  id                         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  source_id                  uuid NOT NULL REFERENCES source(id),
  external_id                text NOT NULL CHECK (length(external_id) > 0),
  version                    integer NOT NULL CHECK (version >= 1),
  supersedes_observation_id  uuid REFERENCES observation(id),
  artifact_id                uuid REFERENCES artifact(id),
  extractor                  text,
  payload                    jsonb NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
  content_hash               text NOT NULL CHECK (content_hash ~ '^[0-9a-f]{64}$'),
  source_event_time          timestamptz,
  ingested_at                timestamptz NOT NULL DEFAULT now(),
  ingestion_run_id           uuid NOT NULL REFERENCES ingestion_run(id),
  -- The version chain is the idempotency key (ADR-014): a concurrent
  -- duplicate insert of the same next version fails here and is retried.
  UNIQUE (source_id, external_id, version),
  CHECK ((version = 1) = (supersedes_observation_id IS NULL)),
  CHECK ((artifact_id IS NULL) = (extractor IS NULL))
);
-- Not unique: content may legitimately return to an earlier value (A -> B -> A).
CREATE INDEX observation_hash_idx ON observation (source_id, external_id, content_hash);
CREATE UNIQUE INDEX observation_single_successor_idx
  ON observation (supersedes_observation_id) WHERE supersedes_observation_id IS NOT NULL;
CREATE INDEX observation_run_idx ON observation (ingestion_run_id);
CREATE INDEX observation_artifact_idx ON observation (artifact_id) WHERE artifact_id IS NOT NULL;
CREATE TRIGGER observation_append_only BEFORE UPDATE ON observation
  FOR EACH ROW EXECUTE FUNCTION threx_forbid_update_except();
CREATE TRIGGER observation_no_delete BEFORE DELETE ON observation
  FOR EACH ROW EXECUTE FUNCTION threx_forbid_delete();

CREATE FUNCTION threx_observation_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE prev observation%ROWTYPE;
BEGIN
  IF NEW.supersedes_observation_id IS NOT NULL THEN
    SELECT * INTO prev FROM observation WHERE id = NEW.supersedes_observation_id;
    IF prev.source_id <> NEW.source_id OR prev.external_id <> NEW.external_id
       OR prev.version + 1 <> NEW.version THEN
      RAISE EXCEPTION 'THREX: an observation must supersede the previous version of the same (source, external_id)'
        USING ERRCODE = 'integrity_constraint_violation';
    END IF;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER observation_version_chain BEFORE INSERT ON observation
  FOR EACH ROW EXECUTE FUNCTION threx_observation_guard();

CREATE TABLE evidence (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  observation_id uuid NOT NULL REFERENCES observation(id),
  locator        jsonb NOT NULL CHECK (threx_valid_locator(locator)),
  excerpt        text NOT NULL,
  content_hash   text NOT NULL CHECK (content_hash ~ '^[0-9a-f]{64}$'),
  created_at     timestamptz NOT NULL DEFAULT now(),
  created_by     uuid NOT NULL REFERENCES actor(id),
  UNIQUE (observation_id, locator)
);
CREATE TRIGGER evidence_append_only BEFORE UPDATE ON evidence
  FOR EACH ROW EXECUTE FUNCTION threx_forbid_update_except();
CREATE TRIGGER evidence_no_delete BEFORE DELETE ON evidence
  FOR EACH ROW EXECUTE FUNCTION threx_forbid_delete();

-- ---------------------------------------------------------------------
-- 5. entities, matches, merges
-- ---------------------------------------------------------------------

CREATE TABLE entity_type (
  name        text PRIMARY KEY CHECK (name ~ '^[a-z][a-z0-9_]*$'),
  description text NOT NULL
);

CREATE TABLE entity (
  id                      uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  entity_type             text NOT NULL REFERENCES entity_type(name),
  canonical_name          text NOT NULL CHECK (length(btrim(canonical_name)) > 0),
  canonical_name_override text CHECK (canonical_name_override IS NULL
                                      OR length(btrim(canonical_name_override)) > 0),
  status                  text NOT NULL DEFAULT 'active'
                          CHECK (status IN ('active','merged','retired')),
  merged_into_id          uuid REFERENCES entity(id),
  created_at              timestamptz NOT NULL DEFAULT now(),
  created_by              uuid NOT NULL REFERENCES actor(id),
  updated_at              timestamptz NOT NULL DEFAULT now(),
  CHECK ((status = 'merged') = (merged_into_id IS NOT NULL)),
  CHECK (merged_into_id IS DISTINCT FROM id)
);
CREATE INDEX entity_type_idx ON entity (entity_type);
CREATE INDEX entity_merged_into_idx ON entity (merged_into_id) WHERE merged_into_id IS NOT NULL;
CREATE INDEX entity_name_trgm_idx ON entity USING gin (canonical_name gin_trgm_ops);
CREATE TRIGGER entity_no_delete BEFORE DELETE ON entity
  FOR EACH ROW EXECUTE FUNCTION threx_forbid_delete();

CREATE FUNCTION threx_entity_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.id <> OLD.id OR NEW.entity_type <> OLD.entity_type
     OR NEW.created_at <> OLD.created_at OR NEW.created_by <> OLD.created_by THEN
    RAISE EXCEPTION 'THREX: entity identity columns are immutable'
      USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  IF NEW.status IS DISTINCT FROM OLD.status
     OR NEW.merged_into_id IS DISTINCT FROM OLD.merged_into_id THEN
    IF OLD.status = 'merged' OR NEW.status = 'merged'
       OR NEW.merged_into_id IS DISTINCT FROM OLD.merged_into_id THEN
      -- merge state may only change from inside the entity_merge sync trigger
      IF pg_trigger_depth() < 2 THEN
        RAISE EXCEPTION 'THREX: merge state changes only by writing entity_merge'
          USING ERRCODE = 'integrity_constraint_violation';
      END IF;
    ELSIF NOT ((OLD.status = 'active'  AND NEW.status = 'retired')
            OR (OLD.status = 'retired' AND NEW.status = 'active')) THEN
      RAISE EXCEPTION 'THREX: invalid entity status transition % -> %', OLD.status, NEW.status
        USING ERRCODE = 'integrity_constraint_violation';
    END IF;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER entity_guard BEFORE UPDATE ON entity
  FOR EACH ROW EXECUTE FUNCTION threx_entity_guard();

CREATE TABLE entity_match (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  observation_id uuid NOT NULL REFERENCES observation(id),
  -- Which part of the observation names the entity (a record can mention several).
  mention        jsonb NOT NULL DEFAULT '{"type":"record"}' CHECK (threx_valid_locator(mention)),
  entity_id      uuid NOT NULL REFERENCES entity(id),
  score          numeric(5,4) NOT NULL CHECK (score BETWEEN 0 AND 1),
  method         text NOT NULL CHECK (length(btrim(method)) > 0),
  rationale      jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(rationale) = 'object'),
  status         text NOT NULL DEFAULT 'proposed'
                 CHECK (status IN ('proposed','accepted','rejected','superseded')),
  supersedes_id  uuid REFERENCES entity_match(id),
  created_at     timestamptz NOT NULL DEFAULT now(),
  created_by     uuid NOT NULL REFERENCES actor(id),
  reviewed_by    uuid REFERENCES actor(id),
  reviewed_at    timestamptz,
  CHECK ((reviewed_by IS NULL) = (reviewed_at IS NULL)),
  CHECK (status NOT IN ('accepted','rejected') OR reviewed_by IS NOT NULL),
  CHECK (status <> 'proposed' OR reviewed_by IS NULL)
);
CREATE INDEX entity_match_entity_idx ON entity_match (entity_id);
CREATE INDEX entity_match_observation_idx ON entity_match (observation_id);
CREATE UNIQUE INDEX entity_match_open_pair_idx
  ON entity_match (observation_id, mention, entity_id) WHERE status IN ('proposed','accepted');
CREATE UNIQUE INDEX entity_match_one_accepted_idx
  ON entity_match (observation_id, mention) WHERE status = 'accepted';
CREATE TRIGGER entity_match_append_only BEFORE UPDATE ON entity_match
  FOR EACH ROW EXECUTE FUNCTION threx_forbid_update_except('status','reviewed_by','reviewed_at');
CREATE TRIGGER entity_match_no_delete BEFORE DELETE ON entity_match
  FOR EACH ROW EXECUTE FUNCTION threx_forbid_delete();

CREATE FUNCTION threx_entity_match_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE prev entity_match%ROWTYPE; ent_status text;
BEGIN
  IF TG_OP = 'INSERT' THEN
    IF NEW.status <> 'proposed' THEN
      RAISE EXCEPTION 'THREX: matches are always created proposed (ADR-004)'
        USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    SELECT status INTO ent_status FROM entity WHERE id = NEW.entity_id;
    IF ent_status <> 'active' THEN
      RAISE EXCEPTION 'THREX: a match must target an active entity (resolve merges first)'
        USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.supersedes_id IS NOT NULL THEN
      SELECT * INTO prev FROM entity_match WHERE id = NEW.supersedes_id;
      IF prev.observation_id <> NEW.observation_id OR prev.mention <> NEW.mention THEN
        RAISE EXCEPTION 'THREX: a match may only supersede a match for the same observation and mention'
          USING ERRCODE = 'integrity_constraint_violation';
      END IF;
    END IF;
  ELSE
    IF NEW.status <> OLD.status THEN
      IF NOT ((OLD.status || '>' || NEW.status) = ANY (ARRAY[
           'proposed>accepted','proposed>rejected','proposed>superseded',
           'accepted>superseded','rejected>superseded'])) THEN
        RAISE EXCEPTION 'THREX: invalid match transition % -> %', OLD.status, NEW.status
          USING ERRCODE = 'integrity_constraint_violation';
      END IF;
      IF NEW.status = 'accepted' THEN
        IF threx_actor_kind(NEW.reviewed_by) <> 'user' THEN
          RAISE EXCEPTION 'THREX: only a user actor may accept a match (ADR-004)'
            USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        SELECT status INTO ent_status FROM entity WHERE id = NEW.entity_id;
        IF ent_status <> 'active' THEN
          RAISE EXCEPTION 'THREX: cannot accept a match to a non-active entity'
            USING ERRCODE = 'integrity_constraint_violation';
        END IF;
      END IF;
    END IF;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER entity_match_guard BEFORE INSERT OR UPDATE ON entity_match
  FOR EACH ROW EXECUTE FUNCTION threx_entity_match_guard();

CREATE TABLE entity_match_event (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  entity_match_id uuid NOT NULL REFERENCES entity_match(id),
  from_status     text CHECK (from_status IN ('proposed','accepted','rejected','superseded')),
  to_status       text NOT NULL CHECK (to_status IN ('proposed','accepted','rejected','superseded')),
  actor_id        uuid NOT NULL REFERENCES actor(id),
  reason          text,
  at              timestamptz NOT NULL DEFAULT now(),
  CHECK (from_status IS NULL OR length(btrim(COALESCE(reason, ''))) > 0)
);
CREATE INDEX entity_match_event_idx ON entity_match_event (entity_match_id, at);
CREATE TRIGGER entity_match_event_append_only BEFORE UPDATE ON entity_match_event
  FOR EACH ROW EXECUTE FUNCTION threx_forbid_update_except();
CREATE TRIGGER entity_match_event_no_delete BEFORE DELETE ON entity_match_event
  FOR EACH ROW EXECUTE FUNCTION threx_forbid_delete();

-- Every match creation / status change must be logged in the same transaction.
CREATE FUNCTION threx_entity_match_event_required() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE v_from text; v_found boolean;
BEGIN
  IF TG_OP = 'UPDATE' THEN
    IF NEW.status = OLD.status THEN RETURN NULL; END IF;
    v_from := OLD.status;
  END IF;
  SELECT true INTO v_found FROM entity_match_event e
   WHERE e.entity_match_id = NEW.id AND e.to_status = NEW.status
     AND e.from_status IS NOT DISTINCT FROM v_from AND e.at = now() LIMIT 1;
  IF v_found IS NOT TRUE THEN
    RAISE EXCEPTION 'THREX: match % changed status without an event row', NEW.id
      USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  IF TG_OP = 'INSERT' AND NEW.supersedes_id IS NOT NULL THEN
    PERFORM 1 FROM entity_match o WHERE o.id = NEW.supersedes_id AND o.status = 'superseded';
    IF NOT FOUND THEN
      RAISE EXCEPTION 'THREX: superseded match % must be marked superseded', NEW.supersedes_id
        USING ERRCODE = 'integrity_constraint_violation';
    END IF;
  ELSIF TG_OP = 'UPDATE' AND NEW.status = 'superseded' THEN
    PERFORM 1 FROM entity_match s WHERE s.supersedes_id = NEW.id;
    IF NOT FOUND THEN
      RAISE EXCEPTION 'THREX: match % marked superseded without a replacement', NEW.id
        USING ERRCODE = 'integrity_constraint_violation';
    END IF;
  END IF;
  RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER entity_match_event_required
  AFTER INSERT OR UPDATE OF status ON entity_match
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
  EXECUTE FUNCTION threx_entity_match_event_required();

CREATE TABLE entity_merge (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  source_entity_id uuid NOT NULL REFERENCES entity(id),
  target_entity_id uuid NOT NULL REFERENCES entity(id),
  actor_id         uuid NOT NULL REFERENCES actor(id),
  reason           text NOT NULL CHECK (length(btrim(reason)) > 0),
  merged_at        timestamptz NOT NULL DEFAULT now(),
  reversed_at      timestamptz,
  reversed_by      uuid REFERENCES actor(id),
  CHECK (source_entity_id <> target_entity_id),
  CHECK ((reversed_at IS NULL) = (reversed_by IS NULL))
);
CREATE UNIQUE INDEX entity_merge_one_active_idx
  ON entity_merge (source_entity_id) WHERE reversed_at IS NULL;
CREATE INDEX entity_merge_target_idx ON entity_merge (target_entity_id);
CREATE TRIGGER entity_merge_append_only BEFORE UPDATE ON entity_merge
  FOR EACH ROW EXECUTE FUNCTION threx_forbid_update_except('reversed_at','reversed_by');
CREATE TRIGGER entity_merge_no_delete BEFORE DELETE ON entity_merge
  FOR EACH ROW EXECUTE FUNCTION threx_forbid_delete();

-- entity_merge is the only writer of entity.status = 'merged' / merged_into_id.
-- Cycles are impossible because both ends must be 'active' (a merged entity
-- is never a target, and an active target has no parent).
CREATE FUNCTION threx_entity_merge_sync() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE v_depth int; v_tstatus text;
BEGIN
  IF TG_OP = 'INSERT' THEN
    IF threx_actor_kind(NEW.actor_id) <> 'user' THEN
      RAISE EXCEPTION 'THREX: merges require a user actor (ADR-009)'
        USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.reversed_at IS NOT NULL THEN
      RAISE EXCEPTION 'THREX: a merge is created in force' USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    SELECT status INTO v_tstatus FROM entity WHERE id = NEW.target_entity_id;
    IF v_tstatus <> 'active' THEN
      RAISE EXCEPTION 'THREX: merge target must be an active entity'
        USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    WITH RECURSIVE down(id, depth) AS (
      SELECT NEW.source_entity_id, 0
      UNION ALL
      SELECT e.id, d.depth + 1 FROM down d JOIN entity e ON e.merged_into_id = d.id
      WHERE d.depth < 10)
    SELECT max(depth) INTO v_depth FROM down;
    IF v_depth + 1 > 10 THEN
      RAISE EXCEPTION 'THREX: merge chain would exceed the depth cap of 10'
        USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    UPDATE entity SET status = 'merged', merged_into_id = NEW.target_entity_id, updated_at = now()
     WHERE id = NEW.source_entity_id AND status = 'active';
    IF NOT FOUND THEN
      RAISE EXCEPTION 'THREX: merge source must be an active entity'
        USING ERRCODE = 'integrity_constraint_violation';
    END IF;
  ELSE
    IF OLD.reversed_at IS NOT NULL THEN
      RAISE EXCEPTION 'THREX: a merge can be reversed only once'
        USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.reversed_at IS NOT NULL THEN
      IF threx_actor_kind(NEW.reversed_by) <> 'user' THEN
        RAISE EXCEPTION 'THREX: unmerging requires a user actor'
          USING ERRCODE = 'integrity_constraint_violation';
      END IF;
      UPDATE entity SET status = 'active', merged_into_id = NULL, updated_at = now()
       WHERE id = NEW.source_entity_id AND status = 'merged'
         AND merged_into_id = NEW.target_entity_id;
      IF NOT FOUND THEN
        RAISE EXCEPTION 'THREX: entity state does not match the merge being reversed'
          USING ERRCODE = 'integrity_constraint_violation';
      END IF;
    END IF;
  END IF;
  RETURN NULL;
END $$;
CREATE TRIGGER entity_merge_sync AFTER INSERT OR UPDATE ON entity_merge
  FOR EACH ROW EXECUTE FUNCTION threx_entity_merge_sync();

-- ---------------------------------------------------------------------
-- 6. predicates and assertions
-- ---------------------------------------------------------------------

-- Reference data: managed by migrations, not by runtime writes.
-- subject_types / object_types may contain '*' (any entity type).
CREATE TABLE predicate (
  name          text PRIMARY KEY CHECK (name ~ '^[a-z][a-z0-9_]*$'),
  kind          text NOT NULL CHECK (kind IN ('relationship','attribute')),
  subject_types text[] NOT NULL CHECK (array_length(subject_types, 1) > 0),
  object_types  text[],
  value_type    text CHECK (value_type IN ('string','date','number','boolean','json')),
  cardinality   text NOT NULL CHECK (cardinality IN ('single','multi')),
  is_identifier boolean NOT NULL DEFAULT false,
  description   text NOT NULL,
  CHECK ((kind = 'relationship' AND array_length(object_types, 1) > 0 AND value_type IS NULL)
      OR (kind = 'attribute' AND object_types IS NULL AND value_type IS NOT NULL)),
  CHECK (NOT is_identifier OR kind = 'attribute')
);

INSERT INTO predicate (name, kind, subject_types, value_type, cardinality, description)
VALUES ('name', 'attribute', ARRAY['*'], 'string', 'multi',
        'A name or alias of the entity. Required by canonical-name derivation.');

CREATE TABLE assertion (
  id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  subject_entity_id uuid NOT NULL REFERENCES entity(id),
  predicate         text NOT NULL REFERENCES predicate(name),
  object_entity_id  uuid REFERENCES entity(id),
  object_value      jsonb,
  value_type        text CHECK (value_type IN ('string','date','number','boolean','json')),
  valid_from        date,
  valid_to          date,
  valid_precision   text CHECK (valid_precision IN ('day','month','year')),
  -- Half-open [valid_from, valid_to); NULL = unbounded.  Stored bounds only;
  -- precision-aware matching is a query-layer concern (open question OQ-016).
  valid_range       daterange GENERATED ALWAYS AS (daterange(valid_from, valid_to, '[)')) STORED,
  recorded_at       timestamptz NOT NULL DEFAULT now(),
  confidence        numeric(4,3) NOT NULL CHECK (confidence BETWEEN 0 AND 1),
  status            text NOT NULL CHECK (status IN ('proposed','accepted','disputed','rejected','superseded')),
  supersedes_id     uuid REFERENCES assertion(id),
  origin_type       text NOT NULL CHECK (origin_type IN ('import_rule','analyst','automated_inference','ai_service')),
  created_by        uuid NOT NULL REFERENCES actor(id),
  method            text NOT NULL CHECK (length(btrim(method)) > 0),
  CHECK ((object_entity_id IS NULL) <> (object_value IS NULL)),
  CHECK ((object_value IS NULL) = (value_type IS NULL)),
  CHECK (valid_from IS NULL OR valid_to IS NULL OR valid_from < valid_to),
  CHECK (valid_precision IS NULL OR valid_from IS NOT NULL OR valid_to IS NOT NULL),
  -- bounds are stored as the first day of their period
  CHECK (valid_precision IS NULL OR valid_precision = 'day'
         OR ((valid_from IS NULL OR date_trunc(valid_precision, valid_from::timestamp)::date = valid_from)
         AND (valid_to   IS NULL OR date_trunc(valid_precision, valid_to::timestamp)::date   = valid_to)))
);
CREATE INDEX assertion_subject_idx ON assertion (subject_entity_id, status);
CREATE INDEX assertion_object_idx ON assertion (object_entity_id, status) WHERE object_entity_id IS NOT NULL;
CREATE INDEX assertion_predicate_idx ON assertion (predicate, status);
CREATE INDEX assertion_valid_range_idx ON assertion USING gist (valid_range);
CREATE INDEX assertion_supersedes_idx ON assertion (supersedes_id) WHERE supersedes_id IS NOT NULL;
-- Exact attribute lookup (identifiers for matching). Query with:
--   WHERE predicate = $1 AND md5(object_value::text) = md5($2::jsonb::text)
CREATE INDEX assertion_attr_lookup_idx ON assertion (predicate, md5(object_value::text))
  WHERE object_value IS NOT NULL;
-- Fuzzy name search over all name assertions (aliases included).
CREATE INDEX assertion_name_trgm_idx ON assertion
  USING gin ((object_value #>> '{}') gin_trgm_ops) WHERE predicate = 'name';

CREATE TRIGGER assertion_append_only BEFORE UPDATE ON assertion
  FOR EACH ROW EXECUTE FUNCTION threx_forbid_update_except('status','valid_range');
CREATE TRIGGER assertion_no_delete BEFORE DELETE ON assertion
  FOR EACH ROW EXECUTE FUNCTION threx_forbid_delete();

CREATE FUNCTION threx_assertion_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
  p predicate%ROWTYPE; v_type text; v_status text; v_kind text;
BEGIN
  IF TG_OP = 'UPDATE' THEN
    IF NEW.status <> OLD.status AND NOT ((OLD.status || '>' || NEW.status) = ANY (ARRAY[
         'proposed>accepted','proposed>rejected','proposed>superseded',
         'accepted>disputed','accepted>superseded',
         'disputed>accepted','disputed>rejected','disputed>superseded',
         'rejected>proposed'])) THEN
      RAISE EXCEPTION 'THREX: invalid assertion transition % -> %', OLD.status, NEW.status
        USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
  END IF;

  -- INSERT
  IF NEW.status NOT IN ('proposed','accepted') THEN
    RAISE EXCEPTION 'THREX: an assertion is created proposed or accepted'
      USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  v_kind := threx_actor_kind(NEW.created_by);
  IF (NEW.origin_type = 'analyst') <> (v_kind = 'user') THEN
    RAISE EXCEPTION 'THREX: analyst origin and user actor go together'
      USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  IF NEW.origin_type IN ('ai_service','automated_inference') AND NEW.status <> 'proposed' THEN
    RAISE EXCEPTION 'THREX: % assertions are created proposed (ADR-006)', NEW.origin_type
      USING ERRCODE = 'integrity_constraint_violation';
  END IF;

  SELECT * INTO p FROM predicate WHERE name = NEW.predicate;
  IF p.kind = 'relationship' THEN
    IF NEW.object_entity_id IS NULL THEN
      RAISE EXCEPTION 'THREX: relationship predicate % needs object_entity_id', p.name
        USING ERRCODE = 'integrity_constraint_violation';
    END IF;
  ELSE
    IF NEW.object_value IS NULL OR NEW.value_type IS DISTINCT FROM p.value_type
       OR NOT threx_json_matches_type(NEW.object_value, NEW.value_type) THEN
      RAISE EXCEPTION 'THREX: attribute predicate % needs a % value', p.name, p.value_type
        USING ERRCODE = 'integrity_constraint_violation';
    END IF;
  END IF;

  SELECT entity_type, status INTO v_type, v_status FROM entity WHERE id = NEW.subject_entity_id;
  IF v_status <> 'active' THEN
    RAISE EXCEPTION 'THREX: subject entity must be active (resolve merges before writing)'
      USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  IF NOT (v_type = ANY (p.subject_types) OR '*' = ANY (p.subject_types)) THEN
    RAISE EXCEPTION 'THREX: predicate % does not allow subject type %', p.name, v_type
      USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  IF p.kind = 'relationship' THEN
    SELECT entity_type, status INTO v_type, v_status FROM entity WHERE id = NEW.object_entity_id;
    IF v_status <> 'active' THEN
      RAISE EXCEPTION 'THREX: object entity must be active (resolve merges before writing)'
        USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NOT (v_type = ANY (p.object_types) OR '*' = ANY (p.object_types)) THEN
      RAISE EXCEPTION 'THREX: predicate % does not allow object type %', p.name, v_type
        USING ERRCODE = 'integrity_constraint_violation';
    END IF;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER assertion_guard BEFORE INSERT OR UPDATE ON assertion
  FOR EACH ROW EXECUTE FUNCTION threx_assertion_guard();

CREATE TABLE assertion_event (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  assertion_id uuid NOT NULL REFERENCES assertion(id),
  from_status  text CHECK (from_status IN ('proposed','accepted','disputed','rejected','superseded')),
  to_status    text NOT NULL CHECK (to_status IN ('proposed','accepted','disputed','rejected','superseded')),
  actor_id     uuid NOT NULL REFERENCES actor(id),
  reason       text,
  at           timestamptz NOT NULL DEFAULT now(),
  CHECK (from_status IS NULL OR length(btrim(COALESCE(reason, ''))) > 0)
);
CREATE INDEX assertion_event_idx ON assertion_event (assertion_id, at);
CREATE TRIGGER assertion_event_append_only BEFORE UPDATE ON assertion_event
  FOR EACH ROW EXECUTE FUNCTION threx_forbid_update_except();
CREATE TRIGGER assertion_event_no_delete BEFORE DELETE ON assertion_event
  FOR EACH ROW EXECUTE FUNCTION threx_forbid_delete();

CREATE FUNCTION threx_assertion_event_required() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE v_from text; v_actor uuid;
BEGIN
  IF TG_OP = 'UPDATE' THEN
    IF NEW.status = OLD.status THEN RETURN NULL; END IF;
    v_from := OLD.status;
  END IF;
  SELECT e.actor_id INTO v_actor FROM assertion_event e
   WHERE e.assertion_id = NEW.id AND e.to_status = NEW.status
     AND e.from_status IS NOT DISTINCT FROM v_from AND e.at = now() LIMIT 1;
  IF v_actor IS NULL THEN
    RAISE EXCEPTION 'THREX: assertion % changed status without an event row', NEW.id
      USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  IF NEW.origin_type IN ('ai_service','automated_inference') AND NEW.status = 'accepted'
     AND threx_actor_kind(v_actor) <> 'user' THEN
    RAISE EXCEPTION 'THREX: only a user actor may accept a % assertion', NEW.origin_type
      USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  IF TG_OP = 'INSERT' AND NEW.supersedes_id IS NOT NULL THEN
    PERFORM 1 FROM assertion o WHERE o.id = NEW.supersedes_id AND o.status = 'superseded';
    IF NOT FOUND THEN
      RAISE EXCEPTION 'THREX: superseded assertion % must be marked superseded', NEW.supersedes_id
        USING ERRCODE = 'integrity_constraint_violation';
    END IF;
  ELSIF TG_OP = 'UPDATE' AND NEW.status = 'superseded' THEN
    PERFORM 1 FROM assertion s WHERE s.supersedes_id = NEW.id;
    IF NOT FOUND THEN
      RAISE EXCEPTION 'THREX: assertion % marked superseded without a replacement', NEW.id
        USING ERRCODE = 'integrity_constraint_violation';
    END IF;
  END IF;
  RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER assertion_event_required
  AFTER INSERT OR UPDATE OF status ON assertion
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
  EXECUTE FUNCTION threx_assertion_event_required();

-- Every entity has an initial 'name' assertion by commit time.
CREATE FUNCTION threx_entity_has_name() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  PERFORM 1 FROM assertion WHERE subject_entity_id = NEW.id AND predicate = 'name';
  IF NOT FOUND THEN
    RAISE EXCEPTION 'THREX: entity % has no name assertion', NEW.id
      USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER entity_has_name AFTER INSERT ON entity
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION threx_entity_has_name();

-- Evidence links: insert-only, withdrawable (never deleted).
CREATE TABLE assertion_evidence (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  assertion_id     uuid NOT NULL REFERENCES assertion(id),
  evidence_id      uuid NOT NULL REFERENCES evidence(id),
  stance           text NOT NULL CHECK (stance IN ('supports','contradicts')),
  note             text,
  linked_at        timestamptz NOT NULL DEFAULT now(),
  linked_by        uuid NOT NULL REFERENCES actor(id),
  withdrawn_at     timestamptz,
  withdrawn_by     uuid REFERENCES actor(id),
  withdrawn_reason text,
  CHECK ((withdrawn_at IS NULL) = (withdrawn_by IS NULL)),
  CHECK ((withdrawn_at IS NULL) = (withdrawn_reason IS NULL))
);
CREATE UNIQUE INDEX assertion_evidence_active_idx
  ON assertion_evidence (assertion_id, evidence_id) WHERE withdrawn_at IS NULL;
CREATE INDEX assertion_evidence_evidence_idx ON assertion_evidence (evidence_id);
CREATE TRIGGER assertion_evidence_append_only BEFORE UPDATE ON assertion_evidence
  FOR EACH ROW EXECUTE FUNCTION threx_forbid_update_except('withdrawn_at','withdrawn_by','withdrawn_reason');
CREATE TRIGGER assertion_evidence_no_delete BEFORE DELETE ON assertion_evidence
  FOR EACH ROW EXECUTE FUNCTION threx_forbid_delete();

CREATE FUNCTION threx_assertion_evidence_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'INSERT' AND NEW.withdrawn_at IS NOT NULL THEN
    RAISE EXCEPTION 'THREX: a link is created active' USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  IF TG_OP = 'UPDATE' AND OLD.withdrawn_at IS NOT NULL THEN
    RAISE EXCEPTION 'THREX: a withdrawn link cannot change' USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER assertion_evidence_guard BEFORE INSERT OR UPDATE ON assertion_evidence
  FOR EACH ROW EXECUTE FUNCTION threx_assertion_evidence_guard();

-- ---------------------------------------------------------------------
-- 7. investigations (workspace objects: editable, never part of the graph)
-- ---------------------------------------------------------------------

CREATE TABLE investigation (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  title      text NOT NULL CHECK (length(btrim(title)) > 0),
  question   text,
  state      jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(state) = 'object'),
  status     text NOT NULL DEFAULT 'open' CHECK (status IN ('open','archived')),
  created_by uuid NOT NULL REFERENCES actor(id),
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX investigation_owner_idx ON investigation (created_by, status);

CREATE TABLE investigation_note (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  investigation_id uuid NOT NULL REFERENCES investigation(id),
  body             text NOT NULL,
  created_by       uuid NOT NULL REFERENCES actor(id),
  created_at       timestamptz NOT NULL DEFAULT now(),
  updated_at       timestamptz NOT NULL DEFAULT now(),
  UNIQUE (id, investigation_id)
);

CREATE TABLE investigation_item (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  investigation_id uuid NOT NULL REFERENCES investigation(id),
  entity_id        uuid REFERENCES entity(id),
  assertion_id     uuid REFERENCES assertion(id),
  evidence_id      uuid REFERENCES evidence(id),
  note_id          uuid,
  query            jsonb CHECK (query IS NULL OR jsonb_typeof(query) = 'object'),
  position         integer NOT NULL CHECK (position >= 0),
  added_by         uuid NOT NULL REFERENCES actor(id),
  added_at         timestamptz NOT NULL DEFAULT now(),
  CHECK (num_nonnulls(entity_id, assertion_id, evidence_id, note_id, query) = 1),
  -- a pinned note must belong to the same investigation
  FOREIGN KEY (note_id, investigation_id) REFERENCES investigation_note (id, investigation_id),
  UNIQUE (investigation_id, position) DEFERRABLE INITIALLY DEFERRED
);
CREATE INDEX investigation_item_entity_idx ON investigation_item (entity_id) WHERE entity_id IS NOT NULL;
CREATE INDEX investigation_item_assertion_idx ON investigation_item (assertion_id) WHERE assertion_id IS NOT NULL;
CREATE INDEX investigation_item_evidence_idx ON investigation_item (evidence_id) WHERE evidence_id IS NOT NULL;

CREATE TABLE finding (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  investigation_id uuid NOT NULL REFERENCES investigation(id),
  statement        text NOT NULL CHECK (length(btrim(statement)) > 0),
  status           text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','confirmed','withdrawn')),
  created_by       uuid NOT NULL REFERENCES actor(id),
  created_at       timestamptz NOT NULL DEFAULT now(),
  updated_at       timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX finding_investigation_idx ON finding (investigation_id);

CREATE TABLE finding_support (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  finding_id   uuid NOT NULL REFERENCES finding(id),
  assertion_id uuid REFERENCES assertion(id),
  evidence_id  uuid REFERENCES evidence(id),
  added_by     uuid NOT NULL REFERENCES actor(id),
  added_at     timestamptz NOT NULL DEFAULT now(),
  CHECK (num_nonnulls(assertion_id, evidence_id) = 1)
);
CREATE INDEX finding_support_finding_idx ON finding_support (finding_id);

-- A confirmed finding always has at least one support link at commit time.
CREATE FUNCTION threx_finding_needs_support() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE v_id uuid;
BEGIN
  IF TG_TABLE_NAME = 'finding' THEN v_id := NEW.id; ELSE v_id := OLD.finding_id; END IF;
  PERFORM 1 FROM finding f WHERE f.id = v_id AND f.status = 'confirmed'
     AND NOT EXISTS (SELECT 1 FROM finding_support s WHERE s.finding_id = f.id);
  IF FOUND THEN
    RAISE EXCEPTION 'THREX: a confirmed finding needs at least one support link (ADR-003)'
      USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER finding_needs_support AFTER INSERT OR UPDATE OF status ON finding
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION threx_finding_needs_support();
CREATE CONSTRAINT TRIGGER finding_support_keeps_support AFTER DELETE ON finding_support
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION threx_finding_needs_support();

-- ---------------------------------------------------------------------
-- 8. derived views (domain-model.md section 8)
-- ---------------------------------------------------------------------

-- Survivor of every entity after following merged_into_id (depth <= 10).
CREATE VIEW entity_survivor AS
WITH RECURSIVE chain (entity_id, current_id, depth) AS (
  SELECT id, id, 0 FROM entity
  UNION ALL
  SELECT c.entity_id, e.merged_into_id, c.depth + 1
  FROM chain c JOIN entity e ON e.id = c.current_id
  WHERE e.merged_into_id IS NOT NULL AND c.depth < 10
)
SELECT DISTINCT ON (entity_id) entity_id, current_id AS survivor_id, depth
FROM chain ORDER BY entity_id, depth DESC;

-- Point lookup of one entity's survivor. Prefer this over filtering the view:
-- PostgreSQL cannot push a predicate into the view's recursive CTE.
CREATE FUNCTION threx_survivor(p_id uuid) RETURNS uuid
LANGUAGE sql STABLE AS $$
  WITH RECURSIVE up (id, depth) AS (
    SELECT id, 0 FROM entity WHERE id = p_id
    UNION ALL
    SELECT e.merged_into_id, up.depth + 1
    FROM up JOIN entity e ON e.id = up.id
    WHERE e.merged_into_id IS NOT NULL AND up.depth < 10)
  SELECT id FROM up ORDER BY depth DESC LIMIT 1
$$;

CREATE VIEW observation_latest AS
SELECT DISTINCT ON (source_id, external_id) *
FROM observation ORDER BY source_id, external_id, version DESC;

CREATE VIEW assertion_unsubstantiated AS
SELECT a.id AS assertion_id
FROM assertion a
WHERE NOT EXISTS (SELECT 1 FROM assertion_evidence ae
                  WHERE ae.assertion_id = a.id AND ae.stance = 'supports' AND ae.withdrawn_at IS NULL);

-- Accepted assertions on a single-valued predicate that disagree over overlapping
-- validity. Subjects are compared after merge resolution.
CREATE VIEW assertion_conflict AS
SELECT a.id AS assertion_a, b.id AS assertion_b, sa.survivor_id AS subject_entity_id, a.predicate
FROM assertion a
JOIN predicate p ON p.name = a.predicate AND p.cardinality = 'single'
JOIN entity_survivor sa ON sa.entity_id = a.subject_entity_id
JOIN assertion b ON b.predicate = a.predicate AND b.id > a.id
JOIN entity_survivor sb ON sb.entity_id = b.subject_entity_id AND sb.survivor_id = sa.survivor_id
WHERE a.status = 'accepted' AND b.status = 'accepted'
  AND a.valid_range && b.valid_range
  AND (a.object_entity_id IS DISTINCT FROM b.object_entity_id
       OR a.object_value IS DISTINCT FROM b.object_value);

-- Provisional (queue semantics are finalized in the ingestion contract):
-- live assertions whose supporting evidence sits on a superseded observation
-- and that have no supporting evidence on the latest version.
CREATE VIEW assertion_needs_rereview AS
SELECT a.id AS assertion_id
FROM assertion a
WHERE a.status IN ('proposed','accepted','disputed')
  AND EXISTS (
    SELECT 1 FROM assertion_evidence ae
    JOIN evidence ev ON ev.id = ae.evidence_id
    JOIN observation o ON o.id = ev.observation_id
    WHERE ae.assertion_id = a.id AND ae.stance = 'supports' AND ae.withdrawn_at IS NULL
      AND EXISTS (SELECT 1 FROM observation n
                  WHERE n.source_id = o.source_id AND n.external_id = o.external_id
                    AND n.version > o.version))
  AND NOT EXISTS (
    SELECT 1 FROM assertion_evidence ae
    JOIN evidence ev ON ev.id = ae.evidence_id
    JOIN observation o ON o.id = ev.observation_id
    WHERE ae.assertion_id = a.id AND ae.stance = 'supports' AND ae.withdrawn_at IS NULL
      AND NOT EXISTS (SELECT 1 FROM observation n
                      WHERE n.source_id = o.source_id AND n.external_id = o.external_id
                        AND n.version > o.version));

-- ---------------------------------------------------------------------
-- 9. Privileges (applied outside migrations, shown for reference)
-- ---------------------------------------------------------------------
-- The application connects as a role that cannot delete or truncate the
-- append-only tables, in addition to the triggers above:
--   REVOKE DELETE, TRUNCATE ON observation, evidence, artifact, entity, entity_match,
--     entity_match_event, entity_merge, assertion, assertion_evidence, assertion_event
--     FROM threx_app;
