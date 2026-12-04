-- =====================================================================
-- THREX migration 002: sightings and the missing-records view
-- Implements ingestion-contract.md section 12 (resolves OQ-001).
-- Apply after 001_baseline.sql:  psql -v ON_ERROR_STOP=1 -1 -f 002_sighting.sql
-- =====================================================================

-- A sighting records that an ingestion run saw an observation: the new
-- observation for a new or changed row, the existing latest observation for an
-- unchanged row. Failed rows get none. Append-only.
CREATE TABLE sighting (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  ingestion_run_id uuid NOT NULL REFERENCES ingestion_run(id),
  observation_id   uuid NOT NULL REFERENCES observation(id),
  seen_at          timestamptz NOT NULL DEFAULT now(),
  UNIQUE (ingestion_run_id, observation_id)
);
CREATE INDEX sighting_observation_idx ON sighting (observation_id);
CREATE TRIGGER sighting_append_only BEFORE UPDATE ON sighting
  FOR EACH ROW EXECUTE FUNCTION threx_forbid_update_except();
CREATE TRIGGER sighting_no_delete BEFORE DELETE ON sighting
  FOR EACH ROW EXECUTE FUNCTION threx_forbid_delete();

CREATE FUNCTION threx_sighting_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE r ingestion_run%ROWTYPE; o observation%ROWTYPE;
BEGIN
  SELECT * INTO r FROM ingestion_run WHERE id = NEW.ingestion_run_id;
  SELECT * INTO o FROM observation WHERE id = NEW.observation_id;
  IF r.source_id <> o.source_id THEN
    RAISE EXCEPTION 'THREX: a run can only sight observations of its own source'
      USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  IF r.status <> 'running' THEN
    RAISE EXCEPTION 'THREX: sightings can only be added while the run is running'
      USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  IF EXISTS (SELECT 1 FROM observation n WHERE n.source_id = o.source_id
             AND n.external_id = o.external_id AND n.version > o.version) THEN
    RAISE EXCEPTION 'THREX: a run can only sight the latest version of a record'
      USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  IF EXISTS (SELECT 1 FROM sighting s JOIN observation so ON so.id = s.observation_id
             WHERE s.ingestion_run_id = NEW.ingestion_run_id AND so.source_id = o.source_id
               AND so.external_id = o.external_id) THEN
    RAISE EXCEPTION 'THREX: a run sights each record once'
      USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER sighting_guard BEFORE INSERT ON sighting
  FOR EACH ROW EXECUTE FUNCTION threx_sighting_guard();

-- Records of a full-snapshot source that were seen in an earlier run but not in
-- the source's latest succeeded run. A partial or failed run is never the
-- reference. Information only: nothing changes status because of this view.
-- A source is a full snapshot when source.configuration #>> '{mapping,snapshot}' = 'full'.
CREATE VIEW record_missing AS
WITH ref AS (
  SELECT DISTINCT ON (source_id) id AS run_id, source_id, started_at
  FROM ingestion_run WHERE status = 'succeeded'
  ORDER BY source_id, started_at DESC, id
), seen AS (
  SELECT o.source_id, o.external_id, s.ingestion_run_id, r.started_at, s.seen_at, s.observation_id
  FROM sighting s
  JOIN observation o ON o.id = s.observation_id
  JOIN ingestion_run r ON r.id = s.ingestion_run_id
)
SELECT DISTINCT ON (l.source_id, l.external_id)
       l.source_id, l.external_id, l.id AS latest_observation_id,
       e.ingestion_run_id AS last_seen_run_id, e.seen_at AS last_seen_at
FROM observation_latest l
JOIN source src ON src.id = l.source_id AND src.configuration #>> '{mapping,snapshot}' = 'full'
JOIN ref ON ref.source_id = l.source_id
JOIN seen e ON e.source_id = l.source_id AND e.external_id = l.external_id
           AND e.started_at < ref.started_at
WHERE NOT EXISTS (SELECT 1 FROM seen x WHERE x.source_id = l.source_id
                  AND x.external_id = l.external_id AND x.ingestion_run_id = ref.run_id)
ORDER BY l.source_id, l.external_id, e.started_at DESC;

-- Privileges (outside migrations): REVOKE DELETE, TRUNCATE ON sighting FROM threx_app;
