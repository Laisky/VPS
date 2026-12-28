DO $$
BEGIN
 IF (SELECT count(*) FROM fixture.items) <> 128 OR
    NOT has_table_privilege('fixture_reader','fixture.items','SELECT') OR
    has_table_privilege('fixture_reader','fixture.items','UPDATE') OR
    NOT has_schema_privilege('fixture_reader','fixture','USAGE') OR
    (SELECT pg_get_userbyid(relowner) FROM pg_class WHERE oid='fixture.items'::regclass) <> 'fixture_owner'
 THEN RAISE EXCEPTION 'data or ACL changed'; END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_extension WHERE extname='vector' AND extversion='0.8.1') OR
    NOT EXISTS (SELECT 1 FROM pg_extension WHERE extname='pgcrypto' AND extversion='1.3')
 THEN RAISE EXCEPTION 'required extensions changed'; END IF;
END $$;
SELECT extname || '=' || extversion FROM pg_extension ORDER BY extname;
SET ROLE fixture_reader;
SET enable_seqscan=off;
SELECT md5(string_agg(row(i.*)::text,',' ORDER BY id)) FROM fixture.items i;
SELECT id FROM fixture.items ORDER BY embedding <-> '[64,1,2]' LIMIT 1;
SELECT id FROM fixture.ivf ORDER BY embedding <-> '[64,1,2]' LIMIT 1;
SELECT id FROM fixture.items WHERE words @@ to_tsquery('simple','128');
SELECT encode(digest('fixture-crypto','sha256'),'hex');
RESET ROLE;
