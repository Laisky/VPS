DO $$
BEGIN
 IF (SELECT count(*) FROM fixture.items) <> 128 OR
    NOT has_table_privilege('fixture_reader','fixture.items','SELECT') OR
    has_table_privilege('fixture_reader','fixture.items','UPDATE') OR
    NOT has_schema_privilege('fixture_reader','fixture','USAGE') OR
    (SELECT pg_get_userbyid(relowner) FROM pg_class WHERE oid='fixture.items'::regclass) <> 'fixture_owner'
 THEN RAISE EXCEPTION 'data or ACL changed'; END IF;
 IF (SELECT count(*) FROM pg_extension WHERE extname IN ('vector','vchord','pg_tokenizer','vchord_bm25','postgis')) <> 5
 THEN RAISE EXCEPTION 'extension missing'; END IF;
END $$;
SELECT extname || '=' || extversion FROM pg_extension ORDER BY extname;
SET ROLE fixture_reader;
SET enable_seqscan=off;
SELECT md5(string_agg(row(i.*)::text,',' ORDER BY id)) FROM fixture.items i;
SELECT id FROM fixture.items ORDER BY embedding <-> '[64,1,2]' LIMIT 1;
SELECT id FROM fixture.items WHERE words @@ to_tsquery('simple','128');
SELECT id FROM fixture.items WHERE ST_DWithin(position,ST_SetSRID(ST_MakePoint(12.8,12.8),4326),0.001);
RESET ROLE;

SET search_path=public,tokenizer_catalog,bm25_catalog;
SELECT id FROM fixture.documents
ORDER BY embedding <&> to_bm25query('fixture.fixture_bm25_idx', tokenize('alpha','fixture_bert')) LIMIT 1;
SELECT tokenize('alpha beta','fixture_bert')::text;
