-- =====================================================================
-- Violation tests for 001_baseline.sql
-- Every rule in domain-model.md section 7 that the database can enforce
-- (and the ADR rules enforced there) gets at least one statement that tries
-- to break it, plus a positive case so a rule cannot "pass" by rejecting
-- everything. Negative tests also check the failure REASON.
--
--   psql -v ON_ERROR_STOP=1 -q -f 001_baseline_tests.sql
--
-- Runs in one transaction that is rolled back at the end.
-- Not covered here (application layer): role permissions, can_read_evidence.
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

-- ---------------------------------------------------------------------
-- Fixtures
-- ---------------------------------------------------------------------
INSERT INTO actor (name, kind, role) VALUES
  ('ana', 'user', 'analyst'), ('vic', 'user', 'viewer'),
  ('importer', 'system', 'analyst'), ('extractor', 'service', 'analyst');
INSERT INTO fx SELECT 'ana', id FROM actor WHERE name = 'ana';
INSERT INTO fx SELECT 'vic', id FROM actor WHERE name = 'vic';
INSERT INTO fx SELECT 'sys', id FROM actor WHERE name = 'importer';
INSERT INTO fx SELECT 'svc', id FROM actor WHERE name = 'extractor';

INSERT INTO entity_type VALUES ('company', 'A company'), ('port', 'A port');
INSERT INTO predicate (name, kind, subject_types, object_types, value_type, cardinality, is_identifier, description) VALUES
  ('owns',                'relationship', ARRAY['company'], ARRAY['company'], NULL,     'multi',  false, 'ownership'),
  ('located_in',          'relationship', ARRAY['company'], ARRAY['port'],    NULL,     'single', false, 'location'),
  ('registered_in',       'attribute',    ARRAY['company'], NULL,             'string', 'single', false, 'jurisdiction'),
  ('incorporated_on',     'attribute',    ARRAY['company'], NULL,             'date',   'single', false, 'incorporation date'),
  ('employee_count',      'attribute',    ARRAY['company'], NULL,             'number', 'single', false, 'headcount'),
  ('registration_number', 'attribute',    ARRAY['company'], NULL,             'string', 'single', true,  'registry id');

INSERT INTO source (name, source_type, created_by) VALUES ('registry', 'csv', pg_temp.id('ana'));
INSERT INTO fx SELECT 's1', id FROM source WHERE name = 'registry';
INSERT INTO ingestion_run (source_id, started_by) VALUES (pg_temp.id('s1'), pg_temp.id('sys'));
INSERT INTO fx SELECT 'r1', id FROM ingestion_run;

-- ---------------------------------------------------------------------
-- Helpers that build valid objects (all events written in the same txn)
-- ---------------------------------------------------------------------
CREATE FUNCTION pg_temp.mk_obs(p_ext text, p_ver int, p_hash text, p_sup uuid DEFAULT NULL) RETURNS uuid
LANGUAGE sql AS $$
  INSERT INTO observation (source_id, external_id, version, supersedes_observation_id, payload, content_hash, ingestion_run_id)
  VALUES (pg_temp.id('s1'), p_ext, p_ver, p_sup, jsonb_build_object('v', p_hash), pg_temp.h(p_hash), pg_temp.id('r1'))
  RETURNING id $$;

CREATE FUNCTION pg_temp.mk_ev(p_obs uuid, p_locator jsonb DEFAULT '{"type":"record"}') RETURNS uuid
LANGUAGE sql AS $$
  INSERT INTO evidence (observation_id, locator, excerpt, content_hash, created_by)
  VALUES (p_obs, p_locator, 'excerpt', pg_temp.h('excerpt'), pg_temp.id('sys'))
  RETURNING id $$;

CREATE FUNCTION pg_temp.mk_assertion(
  p_subject uuid, p_pred text, p_obj uuid DEFAULT NULL, p_val jsonb DEFAULT NULL, p_vtype text DEFAULT NULL,
  p_status text DEFAULT 'accepted', p_origin text DEFAULT 'analyst', p_actor uuid DEFAULT pg_temp.id('ana'),
  p_from date DEFAULT NULL, p_to date DEFAULT NULL, p_prec text DEFAULT NULL, p_sup uuid DEFAULT NULL)
RETURNS uuid LANGUAGE plpgsql AS $$
DECLARE a uuid;
BEGIN
  INSERT INTO assertion (subject_entity_id, predicate, object_entity_id, object_value, value_type,
                         valid_from, valid_to, valid_precision, confidence, status, supersedes_id,
                         origin_type, created_by, method)
  VALUES (p_subject, p_pred, p_obj, p_val, p_vtype, p_from, p_to, p_prec, 0.8, p_status, p_sup,
          p_origin, p_actor, 'test/1')
  RETURNING id INTO a;
  INSERT INTO assertion_event (assertion_id, from_status, to_status, actor_id) VALUES (a, NULL, p_status, p_actor);
  RETURN a;
END $$;

CREATE FUNCTION pg_temp.mk_entity(p_name text, p_type text, p_actor uuid DEFAULT pg_temp.id('ana')) RETURNS uuid
LANGUAGE plpgsql AS $$
DECLARE e uuid;
BEGIN
  INSERT INTO entity (entity_type, canonical_name, created_by) VALUES (p_type, p_name, p_actor) RETURNING id INTO e;
  PERFORM pg_temp.mk_assertion(e, 'name', p_val => to_jsonb(p_name), p_vtype => 'string');
  RETURN e;
END $$;

CREATE FUNCTION pg_temp.set_status(p_a uuid, p_to text, p_actor uuid DEFAULT pg_temp.id('ana'), p_reason text DEFAULT 'test')
RETURNS void LANGUAGE plpgsql AS $$
DECLARE v_from text;
BEGIN
  SELECT status INTO v_from FROM assertion WHERE id = p_a;
  UPDATE assertion SET status = p_to WHERE id = p_a;
  INSERT INTO assertion_event (assertion_id, from_status, to_status, actor_id, reason) VALUES (p_a, v_from, p_to, p_actor, p_reason);
END $$;

CREATE FUNCTION pg_temp.correct(p_old uuid, p_val jsonb, p_mark boolean DEFAULT true) RETURNS uuid
LANGUAGE plpgsql AS $$
DECLARE o assertion%ROWTYPE; n uuid;
BEGIN
  SELECT * INTO o FROM assertion WHERE id = p_old;
  n := pg_temp.mk_assertion(o.subject_entity_id, o.predicate, p_val => p_val, p_vtype => o.value_type, p_sup => p_old);
  IF p_mark THEN PERFORM pg_temp.set_status(p_old, 'superseded'); END IF;
  RETURN n;
END $$;

CREATE FUNCTION pg_temp.link(p_a uuid, p_ev uuid, p_stance text DEFAULT 'supports') RETURNS uuid
LANGUAGE sql AS $$
  INSERT INTO assertion_evidence (assertion_id, evidence_id, stance, linked_by)
  VALUES (p_a, p_ev, p_stance, pg_temp.id('ana')) RETURNING id $$;

CREATE FUNCTION pg_temp.withdraw(p_link uuid) RETURNS void LANGUAGE sql AS $$
  UPDATE assertion_evidence SET withdrawn_at = now(), withdrawn_by = pg_temp.id('ana'), withdrawn_reason = 'mistake'
  WHERE id = p_link $$;

CREATE FUNCTION pg_temp.mk_match(p_obs uuid, p_ent uuid, p_mention jsonb DEFAULT '{"type":"record"}',
                                 p_sup uuid DEFAULT NULL, p_status text DEFAULT 'proposed') RETURNS uuid
LANGUAGE plpgsql AS $$
DECLARE m uuid;
BEGIN
  INSERT INTO entity_match (observation_id, mention, entity_id, score, method, supersedes_id, status, created_by)
  VALUES (p_obs, p_mention, p_ent, 0.9, 'matcher/1', p_sup, p_status, pg_temp.id('sys')) RETURNING id INTO m;
  INSERT INTO entity_match_event (entity_match_id, from_status, to_status, actor_id)
  VALUES (m, NULL, p_status, pg_temp.id('sys'));
  RETURN m;
END $$;

CREATE FUNCTION pg_temp.review_match(p_m uuid, p_to text, p_actor uuid DEFAULT pg_temp.id('ana')) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE v_from text;
BEGIN
  SELECT status INTO v_from FROM entity_match WHERE id = p_m;
  UPDATE entity_match SET status = p_to, reviewed_by = COALESCE(reviewed_by, p_actor),
         reviewed_at = COALESCE(reviewed_at, now()) WHERE id = p_m;
  INSERT INTO entity_match_event (entity_match_id, from_status, to_status, actor_id, reason)
  VALUES (p_m, v_from, p_to, p_actor, 'review');
END $$;

CREATE FUNCTION pg_temp.supersede_match(p_old uuid, p_new_entity uuid, p_mark boolean DEFAULT true) RETURNS uuid
LANGUAGE plpgsql AS $$
DECLARE o entity_match%ROWTYPE; n uuid;
BEGIN
  SELECT * INTO o FROM entity_match WHERE id = p_old;
  n := pg_temp.mk_match(o.observation_id, p_new_entity, o.mention, p_old);
  IF p_mark THEN PERFORM pg_temp.review_match(p_old, 'superseded'); END IF;
  RETURN n;
END $$;

SELECT pg_temp.mk_entity('Acme', 'company')       AS e_acme  \gset
SELECT pg_temp.mk_entity('Beta', 'company')       AS e_beta  \gset
SELECT pg_temp.mk_entity('Gamma', 'company')      AS e_gamma \gset
SELECT pg_temp.mk_entity('Port Helix', 'port')    AS e_port  \gset

-- =====================================================================
-- Invariant 1-2: assertion shape follows the predicate registry (ADR-007)
-- =====================================================================
SELECT pg_temp.ok('I1 relationship assertion accepted',
  format($$SELECT pg_temp.mk_assertion(%L, 'owns', p_obj => %L)$$, :'e_acme', :'e_beta'));
SELECT pg_temp.ok('I1 attribute assertion accepted',
  format($$SELECT pg_temp.mk_assertion(%L, 'registered_in', p_val => '"Panama"', p_vtype => 'string')$$, :'e_acme'));
SELECT pg_temp.ok('I2 relationship to a port accepted',
  format($$SELECT pg_temp.mk_assertion(%L, 'located_in', p_obj => %L)$$, :'e_acme', :'e_port'));
SELECT pg_temp.bad('I1 both object_entity_id and object_value',
  format($$SELECT pg_temp.mk_assertion(%L, 'owns', p_obj => %L, p_val => '"x"', p_vtype => 'string')$$, :'e_acme', :'e_beta'),
  'check constraint');
SELECT pg_temp.bad('I1 neither object_entity_id nor object_value',
  format($$SELECT pg_temp.mk_assertion(%L, 'owns')$$, :'e_acme'),
  'needs object_entity_id');
SELECT pg_temp.bad('I1 relationship predicate with a literal value',
  format($$SELECT pg_temp.mk_assertion(%L, 'owns', p_val => '"x"', p_vtype => 'string')$$, :'e_acme'),
  'needs object_entity_id');
SELECT pg_temp.bad('I1 attribute predicate with an entity object',
  format($$SELECT pg_temp.mk_assertion(%L, 'registered_in', p_obj => %L)$$, :'e_acme', :'e_beta'),
  'needs a string value');
SELECT pg_temp.bad('I2 value_type differs from the predicate',
  format($$SELECT pg_temp.mk_assertion(%L, 'registered_in', p_val => '5', p_vtype => 'number')$$, :'e_acme'),
  'needs a string value');
SELECT pg_temp.bad('I2 JSON type differs from value_type',
  format($$SELECT pg_temp.mk_assertion(%L, 'employee_count', p_val => '"many"', p_vtype => 'number')$$, :'e_acme'),
  'needs a number value');
SELECT pg_temp.bad('I2 date attribute with a non-date string',
  format($$SELECT pg_temp.mk_assertion(%L, 'incorporated_on', p_val => '"banana"', p_vtype => 'date')$$, :'e_acme'),
  'needs a date value');
SELECT pg_temp.ok('I2 date attribute with an ISO date',
  format($$SELECT pg_temp.mk_assertion(%L, 'incorporated_on', p_val => '"2014-03-01"', p_vtype => 'date')$$, :'e_acme'));
SELECT pg_temp.bad('I2 subject type not allowed by the predicate',
  format($$SELECT pg_temp.mk_assertion(%L, 'owns', p_obj => %L)$$, :'e_port', :'e_acme'),
  'does not allow subject type');
SELECT pg_temp.bad('I2 object type not allowed by the predicate',
  format($$SELECT pg_temp.mk_assertion(%L, 'owns', p_obj => %L)$$, :'e_acme', :'e_port'),
  'does not allow object type');

-- =====================================================================
-- Invariant 3 and ADR-005: validity interval and precision
-- =====================================================================
SELECT pg_temp.ok('I3 valid_from before valid_to',
  format($$SELECT pg_temp.mk_assertion(%L, 'registered_in', p_val => '"Malta"', p_vtype => 'string', p_from => '2010-01-01', p_to => '2012-01-01')$$, :'e_acme'));
SELECT pg_temp.bad('I3 valid_from after valid_to',
  format($$SELECT pg_temp.mk_assertion(%L, 'registered_in', p_val => '"Malta"', p_vtype => 'string', p_from => '2012-01-01', p_to => '2010-01-01')$$, :'e_acme'),
  'range lower bound');
SELECT pg_temp.bad('I3 empty interval (valid_from = valid_to)',
  format($$SELECT pg_temp.mk_assertion(%L, 'registered_in', p_val => '"Malta"', p_vtype => 'string', p_from => '2012-01-01', p_to => '2012-01-01')$$, :'e_acme'),
  'check constraint');
SELECT pg_temp.ok('ADR-005 year precision on the first of January',
  format($$SELECT pg_temp.mk_assertion(%L, 'registered_in', p_val => '"Cyprus"', p_vtype => 'string', p_from => '2014-01-01', p_prec => 'year')$$, :'e_acme'));
SELECT pg_temp.ok('ADR-005 month precision on the first of a month',
  format($$SELECT pg_temp.mk_assertion(%L, 'registered_in', p_val => '"Cyprus"', p_vtype => 'string', p_from => '2014-03-01', p_prec => 'month')$$, :'e_acme'));
SELECT pg_temp.bad('ADR-005 year precision with a bound that is not a period start',
  format($$SELECT pg_temp.mk_assertion(%L, 'registered_in', p_val => '"Cyprus"', p_vtype => 'string', p_from => '2014-03-01', p_prec => 'year')$$, :'e_acme'),
  'check constraint');
SELECT pg_temp.bad('ADR-005 precision without any bound',
  format($$SELECT pg_temp.mk_assertion(%L, 'registered_in', p_val => '"Cyprus"', p_vtype => 'string', p_prec => 'year')$$, :'e_acme'),
  'check constraint');

-- =====================================================================
-- Invariant 4: append-only tables (ADR-008)
-- =====================================================================
SELECT pg_temp.mk_assertion(:'e_acme', 'owns', p_obj => :'e_gamma') AS a_imm \gset
SELECT pg_temp.mk_obs('imm-1', 1, 'A') AS o_imm \gset
SELECT pg_temp.mk_ev(:'o_imm') AS ev_imm \gset

SELECT pg_temp.bad('I4 update assertion confidence',
  format($$UPDATE assertion SET confidence = 0.1 WHERE id = %L$$, :'a_imm'), 'append-only');
SELECT pg_temp.bad('I4 update assertion object',
  format($$UPDATE assertion SET object_entity_id = %L WHERE id = %L$$, :'e_beta', :'a_imm'), 'append-only');
SELECT pg_temp.bad('I4 update observation payload',
  format($$UPDATE observation SET payload = '{"v":"tampered"}' WHERE id = %L$$, :'o_imm'), 'append-only');
SELECT pg_temp.bad('I4 update evidence excerpt',
  format($$UPDATE evidence SET excerpt = 'tampered' WHERE id = %L$$, :'ev_imm'), 'append-only');
SELECT pg_temp.bad('I4 delete assertion',
  format($$DELETE FROM assertion WHERE id = %L$$, :'a_imm'), 'never deleted');
SELECT pg_temp.bad('I4 delete observation',
  format($$DELETE FROM observation WHERE id = %L$$, :'o_imm'), 'never deleted');
SELECT pg_temp.bad('I4 delete evidence',
  format($$DELETE FROM evidence WHERE id = %L$$, :'ev_imm'), 'never deleted');
SELECT pg_temp.bad('I4 delete entity',
  format($$DELETE FROM entity WHERE id = %L$$, :'e_gamma'), 'never deleted');
SELECT pg_temp.bad('I4 change entity_type',
  format($$UPDATE entity SET entity_type = 'port' WHERE id = %L$$, :'e_gamma'), 'identity columns');
SELECT pg_temp.ok('I4 entity canonical_name_override may change',
  format($$UPDATE entity SET canonical_name_override = 'Gamma Ltd', updated_at = now() WHERE id = %L$$, :'e_gamma'));
INSERT INTO artifact (source_id, filename, media_type, size_bytes, sha256, storage_uri, created_by)
  VALUES (pg_temp.id('s1'), 'f.pdf', 'application/pdf', 10, repeat('a', 64), 'file:///f', pg_temp.id('sys')) RETURNING id AS art1 \gset
SELECT pg_temp.bad('I4 update artifact sha256',
  format($$UPDATE artifact SET sha256 = repeat('b', 64) WHERE id = %L$$, :'art1'), 'append-only');
SELECT pg_temp.ok('I4 artifact extraction_status may change',
  format($$UPDATE artifact SET extraction_status = 'done' WHERE id = %L$$, :'art1'));
SELECT pg_temp.eq('I4 artifact extraction_status was updated',
  (SELECT extraction_status FROM artifact WHERE id = :'art1'), 'done');
SELECT pg_temp.bad('I4 delete artifact',
  format($$DELETE FROM artifact WHERE id = %L$$, :'art1'), 'never deleted');
SELECT pg_temp.bad('I12 actor is mandatory on evidence',
  format($$INSERT INTO evidence (observation_id, locator, excerpt, content_hash) VALUES (%L, '{"type":"record"}', 'x', pg_temp.h('x'))$$, :'o_imm'),
  'null value');

-- =====================================================================
-- Invariant 5-6: status events and supersession (ADR-008)
-- =====================================================================
SELECT pg_temp.mk_assertion(:'e_beta', 'registered_in', p_val => '"Malta"', p_vtype => 'string') AS a_ev \gset
SELECT pg_temp.bad('I5 creation without an event row',
  format($$INSERT INTO assertion (subject_entity_id, predicate, object_value, value_type, confidence, status, origin_type, created_by, method)
           VALUES (%L, 'registered_in', '"X"', 'string', 0.5, 'accepted', 'analyst', pg_temp.id('ana'), 'test')$$, :'e_beta'),
  'without an event row');
SELECT pg_temp.bad('I5 status change without an event row',
  format($$UPDATE assertion SET status = 'disputed' WHERE id = %L$$, :'a_ev'), 'without an event row');
SELECT pg_temp.bad('I5 invalid transition accepted -> rejected',
  format($$SELECT pg_temp.set_status(%L, 'rejected')$$, :'a_ev'), 'invalid assertion transition');
SELECT pg_temp.ok('I5 accepted -> disputed with event',
  format($$SELECT pg_temp.set_status(%L, 'disputed')$$, :'a_ev'));
SELECT pg_temp.ok('I5 disputed -> accepted with event',
  format($$SELECT pg_temp.set_status(%L, 'accepted')$$, :'a_ev'));
SELECT pg_temp.bad('I5 transition event needs a reason',
  format($$INSERT INTO assertion_event (assertion_id, from_status, to_status, actor_id) VALUES (%L, 'accepted', 'disputed', pg_temp.id('ana'))$$, :'a_ev'),
  'check constraint');
SELECT pg_temp.bad('I5 an assertion cannot be created rejected',
  format($$SELECT pg_temp.mk_assertion(%L, 'registered_in', p_val => '"X"', p_vtype => 'string', p_status => 'rejected')$$, :'e_beta'),
  'created proposed or accepted');
SELECT pg_temp.bad('I5 update an event row',
  format($$UPDATE assertion_event SET reason = 'edited' WHERE assertion_id = %L$$, :'a_ev'), 'append-only');
SELECT pg_temp.bad('I5 delete an event row',
  format($$DELETE FROM assertion_event WHERE assertion_id = %L$$, :'a_ev'), 'never deleted');

SELECT pg_temp.mk_assertion(:'e_beta', 'registered_in', p_val => '"Jersey"', p_vtype => 'string') AS a_corr \gset
SELECT pg_temp.bad('I6 replacement while the old assertion stays accepted',
  format($$SELECT pg_temp.correct(%L, '"Guernsey"', false)$$, :'a_corr'), 'must be marked superseded');
SELECT pg_temp.bad('I6 marked superseded without a replacement',
  format($$SELECT pg_temp.set_status(%L, 'superseded')$$, :'a_corr'), 'without a replacement');
SELECT pg_temp.ok('I6 correction supersedes the old assertion',
  format($$SELECT pg_temp.correct(%L, '"Guernsey"')$$, :'a_corr'));
SELECT pg_temp.eq('I6 old assertion is now superseded',
  (SELECT status FROM assertion WHERE id = :'a_corr'), 'superseded');
SELECT pg_temp.bad('I6 superseded is terminal',
  format($$SELECT pg_temp.set_status(%L, 'accepted')$$, :'a_corr'), 'invalid assertion transition');
SELECT pg_temp.mk_assertion(:'e_beta', 'registered_in', p_val => '"Isle of Man"', p_vtype => 'string', p_status => 'proposed') AS a_prop \gset
SELECT pg_temp.ok('I6 a proposed assertion can be corrected',
  format($$SELECT pg_temp.correct(%L, '"Gibraltar"')$$, :'a_prop'));

-- =====================================================================
-- Invariant 7: observation versions, idempotency key (proposed ADR-014)
-- =====================================================================
SELECT pg_temp.mk_obs('ext-1', 1, 'A') AS v1 \gset
SELECT pg_temp.ok('I7 version 2 supersedes version 1',
  format($$SELECT pg_temp.mk_obs('ext-1', 2, 'B', %L)$$, :'v1'));
SELECT id AS v2 FROM observation WHERE external_id = 'ext-1' AND version = 2 \gset
SELECT pg_temp.ok('I7 content may return to an earlier value (A -> B -> A)',
  format($$SELECT pg_temp.mk_obs('ext-1', 3, 'A', %L)$$, :'v2'));
SELECT id AS v3 FROM observation WHERE external_id = 'ext-1' AND version = 3 \gset
SELECT pg_temp.eq('I7 latest version resolves to version 3',
  (SELECT version::text FROM observation_latest WHERE external_id = 'ext-1'), '3');
SELECT pg_temp.bad('I7 concurrent duplicate of the same next version',
  format($$SELECT pg_temp.mk_obs('ext-1', 3, 'C', %L)$$, :'v2'), 'duplicate key');
SELECT pg_temp.bad('I7 skipping a version',
  format($$SELECT pg_temp.mk_obs('ext-1', 5, 'D', %L)$$, :'v3'), 'must supersede the previous version');
SELECT pg_temp.bad('I7 superseding a record of another external_id',
  format($$SELECT pg_temp.mk_obs('other', 2, 'E', %L)$$, :'v3'), 'must supersede the previous version');
SELECT pg_temp.bad('I7 version 1 cannot supersede anything',
  format($$SELECT pg_temp.mk_obs('ext-9', 1, 'F', %L)$$, :'v3'), 'must supersede the previous version');
SELECT pg_temp.bad('I7 version 2 must supersede something',
  $$SELECT pg_temp.mk_obs('ext-8', 2, 'G')$$, 'check constraint');
SELECT pg_temp.bad('I7 artifact-derived observation needs an extractor',
  $$WITH a AS (INSERT INTO artifact (source_id, filename, media_type, size_bytes, sha256, storage_uri, created_by)
              VALUES (pg_temp.id('s1'), 'h.pdf', 'application/pdf', 1, repeat('d', 64), 'file:///h', pg_temp.id('sys')) RETURNING id)
    INSERT INTO observation (source_id, external_id, version, artifact_id, payload, content_hash, ingestion_run_id)
    SELECT pg_temp.id('s1'), 'doc-1', 1, id, '{}', pg_temp.h('d'), pg_temp.id('r1') FROM a$$, 'check constraint');
SELECT pg_temp.bad('I7 payload must be a JSON object',
  $$INSERT INTO observation (source_id, external_id, version, payload, content_hash, ingestion_run_id)
    VALUES (pg_temp.id('s1'), 'arr', 1, '[1]', pg_temp.h('x'), pg_temp.id('r1'))$$, 'check constraint');

-- =====================================================================
-- Evidence locators (ADR-010) and evidence links (ADR-003)
-- =====================================================================
SELECT pg_temp.mk_obs('loc-1', 1, 'L') AS o_loc \gset
SELECT pg_temp.ok('locator record',    format($$SELECT pg_temp.mk_ev(%L, '{"type":"record"}')$$, :'o_loc'));
SELECT pg_temp.ok('locator csv_row with column',
  format($$SELECT pg_temp.mk_ev(%L, '{"type":"csv_row","row":12,"column":"owner"}')$$, :'o_loc'));
SELECT pg_temp.ok('locator csv_row without column',
  format($$SELECT pg_temp.mk_ev(%L, '{"type":"csv_row","row":13}')$$, :'o_loc'));
SELECT pg_temp.ok('locator json_path',
  format($$SELECT pg_temp.mk_ev(%L, '{"type":"json_path","path":"$.owner.name"}')$$, :'o_loc'));
SELECT pg_temp.ok('locator text_span with page',
  format($$SELECT pg_temp.mk_ev(%L, '{"type":"text_span","page":3,"start":120,"end":340}')$$, :'o_loc'));
SELECT pg_temp.ok('locator text_span without page',
  format($$SELECT pg_temp.mk_ev(%L, '{"type":"text_span","start":1,"end":2}')$$, :'o_loc'));
SELECT pg_temp.bad('locator unknown type',
  format($$SELECT pg_temp.mk_ev(%L, '{"type":"pixel","x":1}')$$, :'o_loc'), 'check constraint');
SELECT pg_temp.bad('locator csv_row with row 0',
  format($$SELECT pg_temp.mk_ev(%L, '{"type":"csv_row","row":0}')$$, :'o_loc'), 'check constraint');
SELECT pg_temp.bad('locator csv_row with a string row',
  format($$SELECT pg_temp.mk_ev(%L, '{"type":"csv_row","row":"12"}')$$, :'o_loc'), 'check constraint');
SELECT pg_temp.bad('locator text_span with start >= end',
  format($$SELECT pg_temp.mk_ev(%L, '{"type":"text_span","start":9,"end":9}')$$, :'o_loc'), 'check constraint');
SELECT pg_temp.bad('locator with an extra key',
  format($$SELECT pg_temp.mk_ev(%L, '{"type":"json_path","path":"$.a","extra":1}')$$, :'o_loc'), 'check constraint');
SELECT pg_temp.bad('locator json_path not rooted at $',
  format($$SELECT pg_temp.mk_ev(%L, '{"type":"json_path","path":"owner"}')$$, :'o_loc'), 'check constraint');
SELECT pg_temp.bad('locator that is not an object',
  format($$SELECT pg_temp.mk_ev(%L, '[1]')$$, :'o_loc'), 'check constraint');
SELECT pg_temp.bad('the same locator twice on one observation',
  format($$SELECT pg_temp.mk_ev(%L, '{"type":"record"}')$$, :'o_loc'), 'duplicate key');

SELECT pg_temp.mk_assertion(:'e_acme', 'employee_count', p_val => '120', p_vtype => 'number') AS a_link \gset
SELECT pg_temp.mk_ev(:'o_loc', '{"type":"json_path","path":"$.employees"}') AS ev_link \gset
SELECT pg_temp.link(:'a_link', :'ev_link') AS lk \gset
SELECT pg_temp.bad('ADR-003 the same active link twice',
  format($$SELECT pg_temp.link(%L, %L)$$, :'a_link', :'ev_link'), 'duplicate key');
SELECT pg_temp.bad('ADR-003 invalid stance',
  format($$INSERT INTO assertion_evidence (assertion_id, evidence_id, stance, linked_by) VALUES (%L, %L, 'maybe', pg_temp.id('ana'))$$, :'a_link', :'ev_link'),
  'check constraint');
SELECT pg_temp.bad('ADR-003 change the stance of an existing link',
  format($$UPDATE assertion_evidence SET stance = 'contradicts' WHERE id = %L$$, :'lk'), 'append-only');
SELECT pg_temp.bad('ADR-003 delete a link',
  format($$DELETE FROM assertion_evidence WHERE id = %L$$, :'lk'), 'never deleted');
SELECT pg_temp.bad('ADR-003 withdrawal without a reason',
  format($$UPDATE assertion_evidence SET withdrawn_at = now(), withdrawn_by = pg_temp.id('ana') WHERE id = %L$$, :'lk'),
  'check constraint');
SELECT pg_temp.eq('ADR-003 supported assertion is not unsubstantiated',
  (SELECT count(*)::text FROM assertion_unsubstantiated WHERE assertion_id = :'a_link'), '0');
SELECT pg_temp.ok('ADR-003 withdraw a link', format($$SELECT pg_temp.withdraw(%L)$$, :'lk'));
SELECT pg_temp.eq('ADR-003 after withdrawal it is unsubstantiated again',
  (SELECT count(*)::text FROM assertion_unsubstantiated WHERE assertion_id = :'a_link'), '1');
SELECT pg_temp.bad('ADR-003 a withdrawn link cannot change',
  format($$UPDATE assertion_evidence SET withdrawn_reason = 'again' WHERE id = %L$$, :'lk'), 'withdrawn link cannot change');
SELECT pg_temp.ok('ADR-003 a corrected link can be added after withdrawal',
  format($$SELECT pg_temp.link(%L, %L, 'contradicts')$$, :'a_link', :'ev_link'));
SELECT pg_temp.eq('ADR-003 a contradicting link alone does not substantiate',
  (SELECT count(*)::text FROM assertion_unsubstantiated WHERE assertion_id = :'a_link'), '1');

-- =====================================================================
-- Origins and who may accept what (ADR-004, ADR-006, ADR-012)
-- =====================================================================
SELECT pg_temp.bad('ADR-012 analyst origin with a system actor',
  format($$SELECT pg_temp.mk_assertion(%L, 'owns', p_obj => %L, p_actor => pg_temp.id('sys'))$$, :'e_beta', :'e_gamma'),
  'analyst origin and user actor');
SELECT pg_temp.bad('ADR-012 import_rule origin with a user actor',
  format($$SELECT pg_temp.mk_assertion(%L, 'owns', p_obj => %L, p_origin => 'import_rule')$$, :'e_beta', :'e_gamma'),
  'analyst origin and user actor');
SELECT pg_temp.ok('ADR-012 an import rule may create an accepted assertion',
  format($$SELECT pg_temp.mk_assertion(%L, 'owns', p_obj => %L, p_origin => 'import_rule', p_actor => pg_temp.id('sys'))$$, :'e_beta', :'e_gamma'));
SELECT pg_temp.bad('ADR-006 ai_service assertion created accepted',
  format($$SELECT pg_temp.mk_assertion(%L, 'owns', p_obj => %L, p_origin => 'ai_service', p_actor => pg_temp.id('svc'))$$, :'e_gamma', :'e_beta'),
  'created proposed');
SELECT pg_temp.mk_assertion(:'e_gamma', 'owns', p_obj => :'e_beta', p_origin => 'ai_service',
                            p_actor => pg_temp.id('svc'), p_status => 'proposed') AS a_ai \gset
SELECT pg_temp.bad('ADR-006 a service cannot accept its own ai_service assertion',
  format($$SELECT pg_temp.set_status(%L, 'accepted', pg_temp.id('svc'))$$, :'a_ai'), 'only a user actor may accept');
SELECT pg_temp.ok('ADR-006 an analyst can accept an ai_service assertion',
  format($$SELECT pg_temp.set_status(%L, 'accepted', pg_temp.id('ana'))$$, :'a_ai'));

-- =====================================================================
-- ADR-004: entity matches
-- =====================================================================
SELECT pg_temp.mk_obs('match-1', 1, 'M') AS o_m \gset
SELECT pg_temp.mk_obs('match-2', 1, 'N') AS o_m2 \gset
SELECT pg_temp.bad('ADR-004 a match cannot be created accepted',
  format($$SELECT pg_temp.mk_match(%L, %L, p_status => 'accepted')$$, :'o_m', :'e_acme'), 'created proposed');
SELECT pg_temp.mk_match(:'o_m', :'e_acme') AS m_a \gset
SELECT pg_temp.mk_match(:'o_m', :'e_beta') AS m_b \gset
SELECT pg_temp.bad('ADR-004 a system actor cannot accept a match',
  format($$SELECT pg_temp.review_match(%L, 'accepted', pg_temp.id('sys'))$$, :'m_a'), 'only a user actor may accept');
SELECT pg_temp.ok('ADR-004 an analyst accepts a match',
  format($$SELECT pg_temp.review_match(%L, 'accepted')$$, :'m_a'));
SELECT pg_temp.bad('ADR-004 a second accepted match for the same mention',
  format($$SELECT pg_temp.review_match(%L, 'accepted')$$, :'m_b'), 'duplicate key');
SELECT pg_temp.ok('ADR-004 a different mention in the same observation can be accepted',
  format($$SELECT pg_temp.review_match(pg_temp.mk_match(%L, %L, '{"type":"json_path","path":"$.buyer"}'), 'accepted')$$, :'o_m', :'e_beta'));
SELECT pg_temp.bad('ADR-004 duplicate open proposal for the same pair',
  format($$SELECT pg_temp.mk_match(%L, %L)$$, :'o_m', :'e_acme'), 'duplicate key');
SELECT pg_temp.bad('ADR-004 score outside 0..1',
  format($$INSERT INTO entity_match (observation_id, entity_id, score, method, created_by) VALUES (%L, %L, 1.5, 'm', pg_temp.id('sys'))$$, :'o_m2', :'e_acme'),
  'check constraint');
SELECT pg_temp.bad('I4 update a match score',
  format($$UPDATE entity_match SET score = 0.1 WHERE id = %L$$, :'m_a'), 'append-only');
SELECT pg_temp.bad('I5 match status change without an event row',
  format($$UPDATE entity_match SET status = 'rejected', reviewed_by = pg_temp.id('ana'), reviewed_at = now() WHERE id = %L$$, :'m_b'),
  'without an event row');
SELECT pg_temp.bad('ADR-004 invalid match transition accepted -> rejected',
  format($$SELECT pg_temp.review_match(%L, 'rejected')$$, :'m_a'), 'invalid match transition');
SELECT pg_temp.bad('I6 match replacement while the old match stays accepted',
  format($$SELECT pg_temp.supersede_match(%L, %L, false)$$, :'m_a', :'e_gamma'), 'must be marked superseded');
SELECT pg_temp.bad('I6 match marked superseded without a replacement',
  format($$SELECT pg_temp.review_match(%L, 'superseded')$$, :'m_a'), 'without a replacement');
SELECT pg_temp.bad('I6 match superseding a match of another observation',
  format($$SELECT pg_temp.mk_match(%L, %L, p_sup => %L)$$, :'o_m2', :'e_gamma', :'m_a'), 'same observation and mention');
SELECT pg_temp.ok('I6 a match is corrected by superseding it',
  format($$SELECT pg_temp.supersede_match(%L, %L)$$, :'m_a', :'e_gamma'));

-- =====================================================================
-- Invariant 8-9: merges (ADR-009)
-- =====================================================================
SELECT pg_temp.mk_entity('M1', 'company') AS m1 \gset
SELECT pg_temp.mk_entity('M2', 'company') AS m2 \gset
SELECT pg_temp.mk_entity('M3', 'company') AS m3 \gset
SELECT pg_temp.mk_entity('M4', 'company') AS m4 \gset
SELECT pg_temp.mk_assertion(:'m1', 'registered_in', p_val => '"UK"', p_vtype => 'string') AS a_m1 \gset
SELECT pg_temp.mk_assertion(:'m2', 'registered_in', p_val => '"FR"', p_vtype => 'string') AS a_m2 \gset

SELECT pg_temp.eq('before merge there is no conflict across M1 and M2',
  (SELECT count(*)::text FROM assertion_conflict WHERE subject_entity_id IN (:'m1', :'m2')), '0');
SELECT md5(string_agg(t::text, '|' ORDER BY t.id)) AS h_assert FROM assertion t \gset
SELECT md5(string_agg(t::text, '|' ORDER BY t.id)) AS h_match  FROM entity_match t \gset

SELECT pg_temp.bad('ADR-009 a system actor cannot merge',
  format($$INSERT INTO entity_merge (source_entity_id, target_entity_id, actor_id, reason) VALUES (%L, %L, pg_temp.id('sys'), 'dup')$$, :'m1', :'m2'),
  'merges require a user actor');
SELECT pg_temp.bad('I8 an entity cannot merge into itself',
  format($$INSERT INTO entity_merge (source_entity_id, target_entity_id, actor_id, reason) VALUES (%L, %L, pg_temp.id('ana'), 'dup')$$, :'m1', :'m1'),
  'check constraint');
SELECT pg_temp.bad('ADR-009 a merge needs a reason',
  format($$INSERT INTO entity_merge (source_entity_id, target_entity_id, actor_id, reason) VALUES (%L, %L, pg_temp.id('ana'), ' ')$$, :'m1', :'m2'),
  'check constraint');
SELECT pg_temp.ok('ADR-009 an analyst merges M1 into M2',
  format($$INSERT INTO entity_merge (source_entity_id, target_entity_id, actor_id, reason) VALUES (%L, %L, pg_temp.id('ana'), 'same registry id')$$, :'m1', :'m2'));
SELECT pg_temp.eq('I8 merged entity has status merged',
  (SELECT status FROM entity WHERE id = :'m1'), 'merged');
SELECT pg_temp.eq('I8 merged entity points at the survivor',
  (SELECT merged_into_id::text FROM entity WHERE id = :'m1'), :'m2');
SELECT pg_temp.eq('I8 survivor view resolves M1 to M2',
  (SELECT survivor_id::text FROM entity_survivor WHERE entity_id = :'m1'), :'m2');
SELECT pg_temp.eq('ADR-007 conflict is detected across merged entities',
  (SELECT count(*)::text FROM assertion_conflict WHERE subject_entity_id = :'m2' AND predicate = 'registered_in'), '1');
SELECT pg_temp.bad('I8 merge into an already merged entity (no cycle possible)',
  format($$INSERT INTO entity_merge (source_entity_id, target_entity_id, actor_id, reason) VALUES (%L, %L, pg_temp.id('ana'), 'cycle')$$, :'m2', :'m1'),
  'target must be an active entity');
SELECT pg_temp.bad('I8 a merged entity cannot be merged again',
  format($$INSERT INTO entity_merge (source_entity_id, target_entity_id, actor_id, reason) VALUES (%L, %L, pg_temp.id('ana'), 'twice')$$, :'m1', :'m3'),
  'duplicate key');
SELECT pg_temp.bad('I8 direct write of merged_into_id',
  format($$UPDATE entity SET merged_into_id = %L WHERE id = %L$$, :'m2', :'m3'), 'merge state changes');
SELECT pg_temp.bad('I8 direct write of status = merged',
  format($$UPDATE entity SET status = 'merged', merged_into_id = %L WHERE id = %L$$, :'m2', :'m3'), 'merge state changes');
SELECT pg_temp.bad('I8 direct un-merge by writing status',
  format($$UPDATE entity SET status = 'active', merged_into_id = NULL WHERE id = %L$$, :'m1'), 'merge state changes');
SELECT pg_temp.bad('I8 retiring a merged entity directly',
  format($$UPDATE entity SET status = 'retired', merged_into_id = NULL WHERE id = %L$$, :'m1'), 'merge state changes');
SELECT pg_temp.bad('I12 a new assertion on a merged entity',
  format($$SELECT pg_temp.mk_assertion(%L, 'registered_in', p_val => '"X"', p_vtype => 'string')$$, :'m1'),
  'subject entity must be active');
SELECT pg_temp.bad('ADR-004 a match to a merged entity',
  format($$SELECT pg_temp.mk_match(%L, %L)$$, :'o_m2', :'m1'), 'active entity');
SELECT pg_temp.ok('ADR-009 an analyst can retire an active entity',
  format($$UPDATE entity SET status = 'retired', updated_at = now() WHERE id = %L$$, :'m3'));
SELECT pg_temp.bad('ADR-009 a retired entity cannot be merged',
  format($$INSERT INTO entity_merge (source_entity_id, target_entity_id, actor_id, reason) VALUES (%L, %L, pg_temp.id('ana'), 'x')$$, :'m3', :'m2'),
  'source must be an active entity');
SELECT pg_temp.bad('ADR-009 nothing can be merged into a retired entity',
  format($$INSERT INTO entity_merge (source_entity_id, target_entity_id, actor_id, reason) VALUES (%L, %L, pg_temp.id('ana'), 'x')$$, :'m4', :'m3'),
  'target must be an active entity');
SELECT pg_temp.bad('I12 a new assertion on a retired entity',
  format($$SELECT pg_temp.mk_assertion(%L, 'registered_in', p_val => '"X"', p_vtype => 'string')$$, :'m3'),
  'subject entity must be active');
SELECT pg_temp.bad('ADR-004 a match to a retired entity',
  format($$SELECT pg_temp.mk_match(%L, %L)$$, :'o_m2', :'m3'), 'active entity');
SELECT pg_temp.ok('ADR-009 a retired entity can be reactivated',
  format($$UPDATE entity SET status = 'active', updated_at = now() WHERE id = %L$$, :'m3'));
SELECT pg_temp.bad('ADR-009 a system actor cannot unmerge',
  format($$UPDATE entity_merge SET reversed_at = now(), reversed_by = pg_temp.id('sys') WHERE source_entity_id = %L AND reversed_at IS NULL$$, :'m1'),
  'unmerging requires a user actor');
SELECT pg_temp.bad('I4 an entity_merge row cannot be edited',
  format($$UPDATE entity_merge SET reason = 'edited' WHERE source_entity_id = %L$$, :'m1'), 'append-only');
SELECT pg_temp.ok('ADR-009 an analyst unmerges',
  format($$UPDATE entity_merge SET reversed_at = now(), reversed_by = pg_temp.id('ana') WHERE source_entity_id = %L AND reversed_at IS NULL$$, :'m1'));
SELECT pg_temp.eq('ADR-009 unmerged entity is active again',
  (SELECT status || '/' || COALESCE(merged_into_id::text, 'none') FROM entity WHERE id = :'m1'), 'active/none');
SELECT pg_temp.eq('ADR-009 survivor of M1 is M1 again',
  (SELECT survivor_id::text FROM entity_survivor WHERE entity_id = :'m1'), :'m1');
SELECT pg_temp.bad('ADR-009 a merge can be reversed only once',
  format($$UPDATE entity_merge SET reversed_at = now(), reversed_by = pg_temp.id('ana') WHERE source_entity_id = %L$$, :'m1'),
  'reversed only once');
SELECT pg_temp.ok('ADR-009 the same pair can be merged again after unmerging',
  format($$INSERT INTO entity_merge (source_entity_id, target_entity_id, actor_id, reason) VALUES (%L, %L, pg_temp.id('ana'), 'again')$$, :'m1', :'m2'));
SELECT pg_temp.ok('ADR-009 unmerge again',
  format($$UPDATE entity_merge SET reversed_at = now(), reversed_by = pg_temp.id('ana') WHERE source_entity_id = %L AND reversed_at IS NULL$$, :'m1'));
SELECT md5(string_agg(t::text, '|' ORDER BY t.id)) AS h_assert2 FROM assertion t \gset
SELECT md5(string_agg(t::text, '|' ORDER BY t.id)) AS h_match2  FROM entity_match t \gset
SELECT pg_temp.eq('I9 merging and unmerging never changed an assertion', :'h_assert2', :'h_assert');
SELECT pg_temp.eq('I9 merging and unmerging never changed a match',     :'h_match2',  :'h_match');

CREATE TEMP TABLE chain (n int PRIMARY KEY, id uuid);
INSERT INTO chain SELECT g, pg_temp.mk_entity('C' || g, 'company') FROM generate_series(0, 11) g;
SELECT pg_temp.ok('I8 ten chained merges are within the depth cap',
  $$INSERT INTO entity_merge (source_entity_id, target_entity_id, actor_id, reason)
    SELECT s.id, t.id, pg_temp.id('ana'), 'chain' FROM chain s JOIN chain t ON t.n = s.n + 1 WHERE s.n < 10 ORDER BY s.n$$);
SELECT pg_temp.eq('I8 survivor of the chain head is the last entity',
  (SELECT survivor_id::text FROM entity_survivor WHERE entity_id = (SELECT id FROM chain WHERE n = 0)),
  (SELECT id::text FROM chain WHERE n = 10));
SELECT pg_temp.bad('I8 the eleventh link exceeds the depth cap',
  $$INSERT INTO entity_merge (source_entity_id, target_entity_id, actor_id, reason)
    SELECT s.id, t.id, pg_temp.id('ana'), 'too deep' FROM chain s JOIN chain t ON t.n = 11 WHERE s.n = 10$$,
  'depth cap');
SELECT pg_temp.ok('I8 unmerging the middle of a chain',
  $$UPDATE entity_merge SET reversed_at = now(), reversed_by = pg_temp.id('ana')
    WHERE source_entity_id = (SELECT id FROM chain WHERE n = 5) AND reversed_at IS NULL$$);
SELECT pg_temp.eq('I8 point-lookup function agrees with the view on a chain',
  (SELECT threx_survivor(id)::text FROM chain WHERE n = 0),
  (SELECT survivor_id::text FROM entity_survivor WHERE entity_id = (SELECT id FROM chain WHERE n = 0)));
SELECT pg_temp.eq('I8 point-lookup of an unmerged entity returns itself',
  (SELECT threx_survivor(id)::text FROM chain WHERE n = 11), (SELECT id::text FROM chain WHERE n = 11));
SELECT pg_temp.eq('I8 chain head now resolves to the entity before the break',
  (SELECT survivor_id::text FROM entity_survivor WHERE entity_id = (SELECT id FROM chain WHERE n = 0)),
  (SELECT id::text FROM chain WHERE n = 5));

-- =====================================================================
-- Conflict view: half-open intervals (ADR-005)
-- =====================================================================
SELECT pg_temp.mk_entity('Hist', 'company') AS e_hist \gset
SELECT pg_temp.mk_assertion(:'e_hist', 'registered_in', p_val => '"Cyprus"', p_vtype => 'string', p_from => '2000-01-01', p_to => '2010-01-01') AS a_h1 \gset
SELECT pg_temp.mk_assertion(:'e_hist', 'registered_in', p_val => '"Malta"',  p_vtype => 'string', p_from => '2010-01-01') AS a_h2 \gset
SELECT pg_temp.eq('ADR-005 adjacent half-open intervals do not conflict',
  (SELECT count(*)::text FROM assertion_conflict WHERE subject_entity_id = :'e_hist'), '0');
SELECT pg_temp.mk_assertion(:'e_hist', 'registered_in', p_val => '"Ireland"', p_vtype => 'string', p_from => '2005-01-01', p_to => '2006-01-01') AS a_h3 \gset
SELECT pg_temp.eq('ADR-007 overlapping single-valued claims conflict',
  (SELECT count(*)::text FROM assertion_conflict WHERE subject_entity_id = :'e_hist'), '1');
SELECT pg_temp.ok('ADR-007 a multi-valued predicate never conflicts',
  format($$SELECT pg_temp.mk_assertion(%L, 'name', p_val => '"Hist Holdings"', p_vtype => 'string')$$, :'e_hist'));
SELECT pg_temp.eq('ADR-007 aliases are not conflicts',
  (SELECT count(*)::text FROM assertion_conflict WHERE subject_entity_id = :'e_hist' AND predicate = 'name'), '0');

-- =====================================================================
-- Re-review queue (ADR-011, provisional)
-- =====================================================================
SELECT pg_temp.mk_obs('rr-1', 1, 'R1') AS o_rr1 \gset
SELECT pg_temp.mk_ev(:'o_rr1') AS ev_rr1 \gset
SELECT pg_temp.mk_assertion(:'e_acme', 'employee_count', p_val => '75', p_vtype => 'number') AS a_rr \gset
SELECT pg_temp.link(:'a_rr', :'ev_rr1');
SELECT pg_temp.eq('ADR-011 unchanged source: not queued',
  (SELECT count(*)::text FROM assertion_needs_rereview WHERE assertion_id = :'a_rr'), '0');
SELECT pg_temp.mk_obs('rr-1', 2, 'R2', :'o_rr1') AS o_rr2 \gset
SELECT pg_temp.eq('ADR-011 changed source: queued for re-review',
  (SELECT count(*)::text FROM assertion_needs_rereview WHERE assertion_id = :'a_rr'), '1');
SELECT pg_temp.link(:'a_rr', pg_temp.mk_ev(:'o_rr2'));
SELECT pg_temp.eq('ADR-011 re-supported by the new version: queue cleared',
  (SELECT count(*)::text FROM assertion_needs_rereview WHERE assertion_id = :'a_rr'), '0');

-- =====================================================================
-- Entities need a name; blank names rejected
-- =====================================================================
SELECT pg_temp.bad('ADR-007 an entity without an initial name assertion',
  $$INSERT INTO entity (entity_type, canonical_name, created_by) VALUES ('company', 'Orphan', pg_temp.id('ana'))$$,
  'has no name assertion');
SELECT pg_temp.bad('ADR-007 a blank canonical_name',
  $$INSERT INTO entity (entity_type, canonical_name, created_by) VALUES ('company', '  ', pg_temp.id('ana'))$$,
  'check constraint');
SELECT pg_temp.bad('an unknown entity type',
  $$INSERT INTO entity (entity_type, canonical_name, created_by) VALUES ('spaceship', 'X', pg_temp.id('ana'))$$,
  'foreign key');

-- =====================================================================
-- Invariant 10: findings need support (ADR-003); investigation internals
-- =====================================================================
INSERT INTO investigation (title, question, created_by) VALUES ('Case 1', 'Who owns Beta?', pg_temp.id('ana')) RETURNING id AS i1 \gset
INSERT INTO investigation (title, created_by) VALUES ('Case 2', pg_temp.id('ana')) RETURNING id AS i2 \gset
INSERT INTO investigation_note (investigation_id, body, created_by) VALUES (:'i1', 'note one', pg_temp.id('ana')) RETURNING id AS n1 \gset
INSERT INTO investigation_note (investigation_id, body, created_by) VALUES (:'i2', 'note two', pg_temp.id('ana')) RETURNING id AS n2 \gset

SELECT pg_temp.bad('I10 a finding created confirmed without support',
  format($$INSERT INTO finding (investigation_id, statement, status, created_by) VALUES (%L, 'Acme owns Beta', 'confirmed', pg_temp.id('ana'))$$, :'i1'),
  'needs at least one support link');
INSERT INTO finding (investigation_id, statement, created_by) VALUES (:'i1', 'Acme owns Beta', pg_temp.id('ana')) RETURNING id AS f1 \gset
SELECT pg_temp.bad('I10 confirming a finding without support',
  format($$UPDATE finding SET status = 'confirmed' WHERE id = %L$$, :'f1'), 'needs at least one support link');
SELECT pg_temp.bad('I10 a support link needs exactly one reference (none)',
  format($$INSERT INTO finding_support (finding_id, added_by) VALUES (%L, pg_temp.id('ana'))$$, :'f1'), 'check constraint');
SELECT pg_temp.bad('I10 a support link needs exactly one reference (two)',
  format($$INSERT INTO finding_support (finding_id, assertion_id, evidence_id, added_by) VALUES (%L, %L, %L, pg_temp.id('ana'))$$, :'f1', :'a_link', :'ev_link'),
  'check constraint');
SELECT pg_temp.ok('I10 add support to a draft finding',
  format($$INSERT INTO finding_support (finding_id, assertion_id, added_by) VALUES (%L, %L, pg_temp.id('ana'))$$, :'f1', :'a_link'));
SELECT pg_temp.ok('I10 confirm a supported finding',
  format($$UPDATE finding SET status = 'confirmed', updated_at = now() WHERE id = %L$$, :'f1'));
SELECT pg_temp.bad('I10 removing the last support of a confirmed finding',
  format($$DELETE FROM finding_support WHERE finding_id = %L$$, :'f1'), 'needs at least one support link');

SELECT pg_temp.ok('investigation item: entity',
  format($$INSERT INTO investigation_item (investigation_id, entity_id, position, added_by) VALUES (%L, %L, 0, pg_temp.id('ana'))$$, :'i1', :'e_acme'));
SELECT pg_temp.ok('investigation item: note of the same investigation',
  format($$INSERT INTO investigation_item (investigation_id, note_id, position, added_by) VALUES (%L, %L, 1, pg_temp.id('ana'))$$, :'i1', :'n1'));
SELECT pg_temp.ok('investigation item: validated query',
  format($$INSERT INTO investigation_item (investigation_id, query, position, added_by) VALUES (%L, '{"op":"neighbors","depth":2}', 2, pg_temp.id('ana'))$$, :'i1'));
SELECT pg_temp.bad('investigation item: two references',
  format($$INSERT INTO investigation_item (investigation_id, entity_id, assertion_id, position, added_by) VALUES (%L, %L, %L, 3, pg_temp.id('ana'))$$, :'i1', :'e_acme', :'a_link'),
  'check constraint');
SELECT pg_temp.bad('investigation item: no reference',
  format($$INSERT INTO investigation_item (investigation_id, position, added_by) VALUES (%L, 3, pg_temp.id('ana'))$$, :'i1'),
  'check constraint');
SELECT pg_temp.bad('investigation item: note from another investigation',
  format($$INSERT INTO investigation_item (investigation_id, note_id, position, added_by) VALUES (%L, %L, 3, pg_temp.id('ana'))$$, :'i1', :'n2'),
  'foreign key');
SELECT pg_temp.bad('investigation item: duplicate position',
  format($$INSERT INTO investigation_item (investigation_id, entity_id, position, added_by) VALUES (%L, %L, 0, pg_temp.id('ana'))$$, :'i1', :'e_beta'),
  'duplicate key');
SELECT pg_temp.ok('investigation item: positions can be swapped in one statement',
  format($$UPDATE investigation_item SET position = 1 - position WHERE investigation_id = %L AND position IN (0, 1)$$, :'i1'));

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
