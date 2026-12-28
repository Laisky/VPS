CREATE EXTENSION vector;
CREATE EXTENSION pgcrypto;
CREATE ROLE fixture_owner NOLOGIN;
CREATE ROLE fixture_reader NOLOGIN;
CREATE SCHEMA fixture AUTHORIZATION fixture_owner;
SET ROLE fixture_owner;
CREATE TYPE fixture.fixture_composite AS (label text, code integer);
CREATE TABLE fixture.items (
  id integer PRIMARY KEY, payload jsonb, fingerprint bytea, bounded char(8),
  unbounded bpchar, embedding vector(3), words tsvector, composite fixture.fixture_composite
);
INSERT INTO fixture.items SELECT n, jsonb_build_object('id', n, 'a', NULL), digest(n::text,'sha256'),
  n::text,n::text,ARRAY[n::real,1::real,2::real]::vector,to_tsvector('simple','text token '||n),
  ROW('value',n)::fixture.fixture_composite FROM generate_series(1,128) n;
CREATE INDEX fixture_vector_idx ON fixture.items USING hnsw(embedding vector_l2_ops);
CREATE INDEX fixture_gin_idx ON fixture.items USING gin(words);
CREATE INDEX fixture_bpchar_idx ON fixture.items(unbounded);
CREATE INDEX fixture_char_idx ON fixture.items(bounded);
CREATE INDEX fixture_include_idx ON fixture.items(id) INCLUDE (unbounded);
CREATE INDEX fixture_expression_idx ON fixture.items((id::text::bpchar));
CREATE TABLE fixture.ivf AS SELECT id,embedding FROM fixture.items;
CREATE INDEX fixture_ivf_idx ON fixture.ivf USING ivfflat(embedding vector_l2_ops) WITH (lists=1);
GRANT USAGE ON SCHEMA fixture TO fixture_reader;
GRANT SELECT ON fixture.items,fixture.ivf TO fixture_reader;
RESET ROLE;
