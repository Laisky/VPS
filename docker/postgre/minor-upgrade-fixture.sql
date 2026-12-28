CREATE EXTENSION vector;
CREATE EXTENSION vchord;
CREATE EXTENSION pg_tokenizer;
CREATE EXTENSION vchord_bm25;
CREATE EXTENSION postgis;
CREATE ROLE fixture_owner NOLOGIN;
CREATE ROLE fixture_reader NOLOGIN;
CREATE SCHEMA fixture AUTHORIZATION fixture_owner;
SET ROLE fixture_owner;
CREATE TYPE fixture.fixture_composite AS (label text, code integer);
CREATE TABLE fixture.items (
  id integer PRIMARY KEY, payload jsonb, fingerprint bytea, bounded char(8),
  unbounded bpchar, position geometry(Point,4326), embedding vector(3),
  words tsvector, composite fixture.fixture_composite
);
INSERT INTO fixture.items SELECT n, jsonb_build_object('id', n, 'a', NULL), decode(md5(n::text),'hex'),
  n::text,n::text,ST_SetSRID(ST_MakePoint(n / 10.0,n / 10.0),4326),
  ARRAY[n::real,1::real,2::real]::vector,to_tsvector('simple', 'text token '||n),
  ROW('value',n)::fixture.fixture_composite FROM generate_series(1,128) n;
CREATE INDEX fixture_vector_idx ON fixture.items USING hnsw(embedding vector_l2_ops);
CREATE INDEX fixture_vchord_idx ON fixture.items USING vchordrq(embedding vector_l2_ops);
CREATE INDEX fixture_gis_idx ON fixture.items USING gist(position);
CREATE INDEX fixture_gin_idx ON fixture.items USING gin(words);
CREATE INDEX fixture_bpchar_idx ON fixture.items(unbounded);
CREATE INDEX fixture_char_idx ON fixture.items(bounded);
CREATE INDEX fixture_include_idx ON fixture.items(id) INCLUDE (unbounded);
CREATE INDEX fixture_expression_idx ON fixture.items((id::text::bpchar));
GRANT USAGE ON SCHEMA fixture TO fixture_reader;
GRANT SELECT ON fixture.items TO fixture_reader;
RESET ROLE;

SET search_path=public,tokenizer_catalog,bm25_catalog;
SELECT create_tokenizer('fixture_bert', $$model = "bert_base_uncased"$$);
CREATE TABLE fixture.documents (id integer PRIMARY KEY, embedding bm25vector);
INSERT INTO fixture.documents VALUES
  (1, tokenize('alpha alpha postgres','fixture_bert')),
  (2, tokenize('beta gamma database','fixture_bert'));
CREATE INDEX fixture_bm25_idx ON fixture.documents USING bm25(embedding bm25_ops);
GRANT SELECT ON fixture.documents TO fixture_reader;
