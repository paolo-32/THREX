-- =====================================================================
-- Violation tests for 002_sighting.sql
--   psql -v ON_ERROR_STOP=1 -q -f 001_baseline.sql ; psql ... -f 002_sighting.sql
--   psql -v ON_ERROR_STOP=1 -q -f 002_sighting_tests.sql
-- One transaction, rolled back at the end.
-- =====================================================================
\set ON_ERROR_STOP on
\set QUIET on
\o /dev/null
BEGIN;

CREATE TEMP TABLE results (label text, pass boolean, detail text);
CREATE TEMP TABLE fx (k text PRIMARY KEY, v uuid);
CREATE FUNCTION pg_temp.id(p_k text) RETURNS uuid LANGUAGE sql STABLE AS $$ SELECT v FROM fx WHERE k = p_k $$;

-- must succeed (effects are kept)
CREATE FUNCTION pg_temp.ok(p_label text, p_stmt text) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
  BEGIN
    EXECUTE p_stmt;
    SET CONSTRAINTS ALL IMMEDIATE;
  EXCEPTION WHEN OTHERS THEN
    SET CONSTRAINTS ALL DEFERRED;
    INSERT INTO results VALUES (p_label, false, 'raised: ' || SQLERRM);
    RETURN;
  END;
  SET CONSTRAINTS ALL DEFERRED;
  INSERT INTO results VALUES (p_label, true, NULL);
END $$;

-- must fail, for the expected reason (effects are always rolled back)
CREATE FUNCTION pg_temp.bad(p_label text, p_stmt text, p_expect text) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
  BEGIN
    EXECUTE p_stmt;
    SET CONSTRAINTS ALL IMMEDIATE;
    RAISE EXCEPTION 'ACCEPTED' USING ERRCODE = 'P0099';
  EXCEPTION WHEN OTHERS THEN
    SET CONSTRAINTS ALL DEFERRED;
    IF SQLSTATE = 'P0099' THEN
      INSERT INTO results VALUES (p_label, false, 'statement was accepted');
    ELSIF position(p_expect IN SQLERRM) = 0 THEN
      INSERT INTO results VALUES (p_label, false, 'failed for another reason: ' || SQLERRM);
    ELSE
      INSERT INTO results VALUES (p_label, true, NULL);
    END IF;
  END;
END $$;

CREATE FUNCTION pg_temp.eq(p_label text, p_actual text, p_expected text) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
  INSERT INTO results VALUES (p_label, p_actual IS NOT DISTINCT FROM p_expected,
    CASE WHEN p_actual IS NOT DISTINCT FROM p_expected THEN NULL
         ELSE 'got ' || COALESCE(p_actual, 'NULL') || ', expected ' || COALESCE(p_expected, 'NULL') END);
END $$;

CREATE FUNCTION pg_temp.h(p_text text) RETURNS text LANGUAGE sql IMMUTABLE AS
$$ SELECT encode(sha256(convert_to(p_text, 'UTF8')), 'hex') $$;


INSERT INTO actor (name, kind, role) VALUES ('ana', 'user', 'analyst'), ('importer', 'system', 'analyst');
INSERT INTO fx SELECT 'ana', id FROM actor WHERE name = 'ana';
INSERT INTO fx SELECT 'sys', id FROM actor WHERE name = 'importer';
INSERT INTO source (name, source_type, configuration, created_by) VALUES
  ('full_src',  'csv', '{"mapping":{"snapshot":"full"}}', pg_temp.id('ana')),
  ('delta_src', 'csv', '{"mapping":{"snapshot":"delta"}}', pg_temp.id('ana')),
  ('bare_src',  'csv', '{}', pg_temp.id('ana'));
INSERT INTO fx SELECT 'full', id FROM source WHERE name = 'full_src';
INSERT INTO fx SELECT 'delta', id FROM source WHERE name = 'delta_src';
INSERT INTO fx SELECT 'bare', id FROM source WHERE name = 'bare_src';

-- run at a fixed minute offset; status 'running' has no finish time
CREATE FUNCTION pg_temp.mk_run(p_src text, p_min int, p_status text DEFAULT 'running') RETURNS uuid
LANGUAGE sql AS $$
  INSERT INTO ingestion_run (source_id, started_at, finished_at, status, started_by)
  VALUES (pg_temp.id(p_src), timestamptz '2026-01-01 00:00+00' + make_interval(mins => p_min),
          CASE WHEN p_status = 'running' THEN NULL
               ELSE timestamptz '2026-01-01 00:00+00' + make_interval(mins => p_min, secs => 30) END,
          p_status, pg_temp.id('sys'))
  RETURNING id $$;

CREATE FUNCTION pg_temp.mk_obs(p_src text, p_ext text, p_ver int, p_run uuid, p_sup uuid DEFAULT NULL) RETURNS uuid
LANGUAGE sql AS $$
  INSERT INTO observation (source_id, external_id, version, supersedes_observation_id, payload, content_hash, ingestion_run_id)
  VALUES (pg_temp.id(p_src), p_ext, p_ver, p_sup, jsonb_build_object('v', p_ver), pg_temp.h(p_ext || p_ver), p_run)
  RETURNING id $$;

CREATE FUNCTION pg_temp.sight(p_run uuid, p_obs uuid) RETURNS void
LANGUAGE sql AS $$ INSERT INTO sighting (ingestion_run_id, observation_id) VALUES (p_run, p_obs) $$;

CREATE FUNCTION pg_temp.finish(p_run uuid, p_status text) RETURNS void LANGUAGE sql AS
$$ UPDATE ingestion_run SET status = p_status, finished_at = started_at + interval '30 seconds' WHERE id = p_run $$;

CREATE FUNCTION pg_temp.missing(p_src text) RETURNS text LANGUAGE sql AS $$
  SELECT COALESCE(string_agg(external_id, ',' ORDER BY external_id), '')
  FROM record_missing WHERE source_id = pg_temp.id(p_src) $$;

-- ---------------------------------------------------------------------
-- Sighting guards
-- ---------------------------------------------------------------------
SELECT pg_temp.mk_run('bare', 0) AS r1 \gset
SELECT pg_temp.mk_obs('bare', 'A', 1, :'r1') AS a1 \gset
SELECT pg_temp.mk_obs('bare', 'B', 1, :'r1') AS b1 \gset
SELECT pg_temp.mk_obs('delta', 'A', 1, :'r1') AS delta_a1 \gset

SELECT pg_temp.ok('sighting: latest version in a running run of its own source',
  format($$SELECT pg_temp.sight(%L, %L)$$, :'r1', :'a1'));
SELECT pg_temp.bad('sighting: same observation twice in a run',
  format($$SELECT pg_temp.sight(%L, %L)$$, :'r1', :'a1'), 'sights each record once');
SELECT pg_temp.bad('sighting: observation of another source',
  format($$SELECT pg_temp.sight(%L, %L)$$, :'r1', :'delta_a1'), 'own source');

SELECT pg_temp.mk_obs('bare', 'A', 2, :'r1', :'a1') AS a2 \gset
SELECT pg_temp.bad('sighting: superseded version',
  format($$SELECT pg_temp.sight(%L, %L)$$, :'r1', :'a1'), 'latest version');
SELECT pg_temp.bad('sighting: second version of a record already sighted in the run',
  format($$SELECT pg_temp.sight(%L, %L)$$, :'r1', :'a2'), 'sights each record once');
SELECT pg_temp.ok('sighting: a record can be sighted by later runs',
  format($$SELECT pg_temp.sight(pg_temp.mk_run('bare', 5), %L)$$, :'a2'));

SELECT pg_temp.mk_run('bare', 100, 'succeeded') AS r_done \gset
SELECT pg_temp.bad('sighting: run no longer running',
  format($$SELECT pg_temp.sight(%L, %L)$$, :'r_done', :'b1'), 'while the run is running');
SELECT pg_temp.bad('sighting: update',
  format($$UPDATE sighting SET seen_at = now() + interval '1 day' WHERE observation_id = %L$$, :'a2'), 'append-only');
SELECT pg_temp.bad('sighting: delete',
  format($$DELETE FROM sighting WHERE observation_id = %L$$, :'a2'), 'never deleted');
SELECT pg_temp.bad('sighting: unknown run',
  format($$INSERT INTO sighting (ingestion_run_id, observation_id) VALUES (gen_random_uuid(), %L)$$, :'b1'), 'foreign key');
SELECT pg_temp.bad('sighting: no observation',
  format($$INSERT INTO sighting (ingestion_run_id, observation_id) VALUES (%L, NULL)$$, :'r1'), 'not-null');

-- ---------------------------------------------------------------------
-- record_missing
-- ---------------------------------------------------------------------
-- full snapshot: run 1 saw A and B, run 2 (latest succeeded) saw only A
SELECT pg_temp.mk_run('full', 200) AS m1 \gset
SELECT pg_temp.mk_obs('full', 'C', 1, :'m1') AS c1 \gset
SELECT pg_temp.mk_obs('full', 'D', 1, :'m1') AS d1 \gset
SELECT pg_temp.sight(:'m1', :'c1'), pg_temp.sight(:'m1', :'d1');
SELECT pg_temp.finish(:'m1', 'succeeded');
SELECT pg_temp.mk_run('full', 300) AS m2 \gset
SELECT pg_temp.sight(:'m2', :'c1');
SELECT pg_temp.finish(:'m2', 'succeeded');
SELECT pg_temp.eq('missing: record absent from the latest succeeded run is listed', pg_temp.missing('full'), 'D');

SELECT pg_temp.mk_run('full', 400, 'partial') AS m3 \gset
SELECT pg_temp.eq('missing: a partial run is not the reference (D still listed, C not)', pg_temp.missing('full'), 'D');
SELECT pg_temp.mk_run('full', 410, 'failed') AS m4 \gset
SELECT pg_temp.eq('missing: a failed run is not the reference', pg_temp.missing('full'), 'D');

SELECT pg_temp.mk_run('full', 500) AS m5 \gset
SELECT pg_temp.sight(:'m5', :'c1'), pg_temp.sight(:'m5', :'d1');
SELECT pg_temp.finish(:'m5', 'succeeded');
SELECT pg_temp.eq('missing: a record that reappears leaves the report', pg_temp.missing('full'), '');

-- a record changed in the latest run is not missing
SELECT pg_temp.mk_run('full', 600) AS m6 \gset
SELECT pg_temp.mk_obs('full', 'C', 2, :'m6', :'c1') AS c2 \gset
SELECT pg_temp.sight(:'m6', :'c2');
SELECT pg_temp.finish(:'m6', 'succeeded');
SELECT pg_temp.eq('missing: only records not seen in the latest run are listed (D, not C)', pg_temp.missing('full'), 'D');

-- delta and unconfigured sources never produce a report
SELECT pg_temp.mk_run('delta', 200) AS dm1 \gset
SELECT pg_temp.mk_obs('delta', 'X', 1, :'dm1') AS dx1 \gset
SELECT pg_temp.sight(:'dm1', :'dx1');
SELECT pg_temp.finish(:'dm1', 'succeeded');
SELECT pg_temp.mk_run('delta', 300) AS dm2 \gset
SELECT pg_temp.finish(:'dm2', 'succeeded');
SELECT pg_temp.eq('missing: delta source has no report', pg_temp.missing('delta'), '');
SELECT pg_temp.mk_run('bare', 200) AS bm1 \gset
SELECT pg_temp.mk_obs('bare', 'Y', 1, :'bm1') AS by1 \gset
SELECT pg_temp.sight(:'bm1', :'by1');
SELECT pg_temp.finish(:'bm1', 'succeeded');
SELECT pg_temp.mk_run('bare', 300) AS bm2 \gset
SELECT pg_temp.finish(:'bm2', 'succeeded');
SELECT pg_temp.eq('missing: source without a mapping has no report', pg_temp.missing('bare'), '');

-- the view changes nothing
SELECT pg_temp.eq('missing: report does not touch assertions or entities',
  (SELECT count(*)::text FROM assertion) || '/' || (SELECT count(*)::text FROM entity), '0/0');

-- =====================================================================
-- Report
-- =====================================================================
\o
\set QUIET off
\echo
\echo '--- failures ---'
SELECT label, detail FROM results WHERE NOT pass;
\echo '--- summary ---'
SELECT count(*) FILTER (WHERE pass) AS passed, count(*) FILTER (WHERE NOT pass) AS failed FROM results;
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM results WHERE NOT pass) THEN
    RAISE EXCEPTION '% test(s) failed', (SELECT count(*) FROM results WHERE NOT pass);
  END IF;
END $$;
ROLLBACK;
