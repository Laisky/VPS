-- Catalog-only triage. Run separately in each database, as an authorized operator.
-- These are candidates, not proof of corruption; consult the release notes.
BEGIN READ ONLY;
SELECT extname, extversion FROM pg_extension ORDER BY extname;
SELECT n.nspname AS schema_name, c.relname AS index_name
FROM pg_index i
JOIN pg_class c ON c.oid=i.indexrelid
JOIN pg_namespace n ON n.oid=c.relnamespace
JOIN pg_am a ON a.oid=c.relam
WHERE a.amname='btree' AND EXISTS (
    SELECT 1 FROM pg_attribute k
    WHERE k.attrelid=i.indexrelid AND k.attnum BETWEEN 1 AND i.indnkeyatts
      AND k.atttypid='pg_catalog.bpchar'::regtype AND k.atttypmod=-1
)
ORDER BY 1,2;
SELECT n.nspname AS schema_name, c.relname AS gin_candidate
FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
JOIN pg_am a ON a.oid=c.relam
WHERE a.amname='gin' AND c.relkind='i'
ORDER BY 1,2;
COMMIT;
