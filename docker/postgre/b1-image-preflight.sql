-- Read-only B1-specific release gate. Run in every connectable database; do not
-- enable template0 connections or alter any catalog to bypass a coverage gap.
-- Only metadata and aggregate counts, no application rows or credentials.
BEGIN READ ONLY;
SET LOCAL statement_timeout='5s';

DO $$
BEGIN
  IF EXISTS (
    SELECT 1 FROM pg_extension
    WHERE (extname,extversion) NOT IN (
      ('plpgsql','1.0'), ('vector','0.8.1'), ('pgcrypto','1.3'), ('pg_stat_statements','1.11')
    )
  ) THEN RAISE EXCEPTION 'B1 image gate: unsupported installed extension or version'; END IF;

  IF EXISTS (
    SELECT 1 FROM pg_proc p JOIN pg_language l ON l.oid=p.prolang
    WHERE l.lanname='c' AND (p.probin IS NULL OR p.probin NOT IN (
      '$libdir/cyrillic_and_mic', '$libdir/dict_snowball', '$libdir/euc2004_sjis2004',
      '$libdir/euc_cn_and_mic', '$libdir/euc_jp_and_sjis', '$libdir/euc_kr_and_mic',
      '$libdir/euc_tw_and_big5', '$libdir/latin2_and_win1250', '$libdir/latin_and_mic',
      '$libdir/plpgsql', '$libdir/utf8_and_big5', '$libdir/utf8_and_cyrillic',
      '$libdir/utf8_and_euc2004', '$libdir/utf8_and_euc_cn', '$libdir/utf8_and_euc_jp',
      '$libdir/utf8_and_euc_kr', '$libdir/utf8_and_euc_tw', '$libdir/utf8_and_gb18030',
      '$libdir/utf8_and_gbk', '$libdir/utf8_and_iso8859', '$libdir/utf8_and_iso8859_1',
      '$libdir/utf8_and_johab', '$libdir/utf8_and_sjis', '$libdir/utf8_and_sjis2004',
      '$libdir/utf8_and_uhc', '$libdir/utf8_and_win', '$libdir/vector',
      '$libdir/pgcrypto', '$libdir/pg_stat_statements'
    ))
  ) THEN RAISE EXCEPTION 'B1 image gate: unsupported dynamic C library'; END IF;

  -- Existing full image and candidate preload lists are the only expected sets.
  IF regexp_replace(current_setting('shared_preload_libraries'),'\s','','g') NOT IN (
    'vchord,vchord_bm25,vector,pg_tokenizer,pg_stat_statements', 'vector,pg_stat_statements'
  ) OR current_setting('session_preload_libraries') <> '' OR
       current_setting('local_preload_libraries') <> '' OR
       current_setting('dynamic_library_path') <> '$libdir'
  THEN RAISE EXCEPTION 'B1 image gate: unexpected cluster/session preload configuration'; END IF;

  IF EXISTS (
    SELECT 1 FROM pg_db_role_setting s CROSS JOIN LATERAL unnest(s.setconfig) c
    WHERE split_part(c,'=',1) IN ('shared_preload_libraries','session_preload_libraries',
      'local_preload_libraries','dynamic_library_path')
  ) THEN RAISE EXCEPTION 'B1 image gate: database/role library override'; END IF;
END $$;
SELECT extname, extversion FROM pg_extension ORDER BY extname;
SELECT count(*) AS connectable_databases FROM pg_database WHERE datallowconn;
SELECT count(*) AS nonconnectable_databases FROM pg_database WHERE NOT datallowconn;
SELECT count(*) AS dynamic_c_functions FROM pg_proc p JOIN pg_language l ON l.oid=p.prolang WHERE l.lanname='c';
COMMIT;
