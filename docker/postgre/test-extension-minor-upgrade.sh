#!/usr/bin/env bash
# Disposable synthetic data, isolated containers, unique disposable volumes.
set -Eeuo pipefail
dir="$(cd -- "$(dirname -- "$0")" && pwd -P)"
image="$1"
old_image=ppcelery/postgres@sha256:f2ed2eb8bed72acba221a352cd913961c0d2fe9b4eb233ddb49e8888490cdf68
suffix="$$-$RANDOM"
old="pg-minor-old-$suffix"
new="pg-minor-new-$suffix"
restored="pg-minor-restore-$suffix"
rollback="pg-minor-rollback-$suffix"
volume="pg-minor-data-$suffix"
backup="pg-minor-backup-$suffix"
tmp="$(mktemp -d)"
cleanup() {
  docker rm -fv "$old" "$new" "$restored" "$rollback" >/dev/null 2>&1 || true
  docker volume rm "$volume" "$backup" >/dev/null 2>&1 || true
  rm -f "$tmp/globals.sql" "$tmp/fixture.dump" "$tmp/preflight.log"
  rmdir "$tmp"
}
trap cleanup EXIT
wait_for_server() {
  local name="$1"
  for _ in $(seq 1 90); do
    if docker exec "$name" pg_isready -h localhost -U postgres -d fixture >/dev/null 2>&1; then return; fi
    if [[ "$(docker inspect --format '{{.State.Running}}' "$name")" != true ]]; then break; fi
    sleep 1
  done
  docker logs "$name"
  return 1
}
sql() { docker exec -i "$1" psql -X -U postgres -d fixture -v ON_ERROR_STOP=1 -Atq; }
docker volume create "$volume" >/dev/null
docker volume create "$backup" >/dev/null
docker run -d --network none --name "$old" -e POSTGRES_PASSWORD=synthetic-test-only \
  -e POSTGRES_DB=fixture -v "$volume:/var/lib/postgresql/data" -v "$backup:/rollback" "$old_image" >/dev/null
wait_for_server "$old"
sql "$old" < "$dir/minor-upgrade-fixture.sql"
before="$(sql "$old" < "$dir/minor-upgrade-verify.sql")"
[[ -n "$before" ]]
preflight="$(sql "$old" < "$dir/upgrade-preflight-17-12.sql")"
grep -Fx 'fixture|fixture_bpchar_idx' <<< "$preflight" >/dev/null
grep -Fx 'fixture|fixture_expression_idx' <<< "$preflight" >/dev/null
grep -Fx 'fixture|fixture_gin_idx' <<< "$preflight" >/dev/null
if grep -Eq '^fixture\|fixture_(char|include)_idx$' <<< "$preflight"; then
  echo "Catalog preflight falsely classified a bounded or INCLUDE key" >&2; exit 1
fi
sql "$old" < "$dir/b1-image-preflight.sql" >/dev/null
# Prove fail-closed behavior against real optional extension membership and
# direct C-library references/DB-role settings without executing unsafe code.
sql "$old" <<< 'CREATE EXTENSION vchord;'
if sql "$old" < "$dir/b1-image-preflight.sql" > "$tmp/preflight.log" 2>&1; then
  echo "Optional extension was incorrectly admitted" >&2; exit 1
fi
grep -F 'unsupported installed extension or version' "$tmp/preflight.log" >/dev/null
sql "$old" <<'SQL'
DO $$
DECLARE symbol text; library text;
BEGIN
  SELECT prosrc,probin INTO STRICT symbol,library FROM pg_proc
  WHERE probin LIKE '%vchord%' ORDER BY oid LIMIT 1;
  -- Validate only the external symbol; this synthetic alias is never invoked.
  EXECUTE format('CREATE FUNCTION fixture.noncore_probe() RETURNS integer LANGUAGE C AS %L,%L',
    library,symbol);
END $$;
DROP EXTENSION vchord;
SQL
if sql "$old" < "$dir/b1-image-preflight.sql" > "$tmp/preflight.log" 2>&1; then
  echo "Unregistered C-library dependency was incorrectly admitted" >&2; exit 1
fi
grep -F 'unsupported dynamic C library' "$tmp/preflight.log" >/dev/null
sql "$old" <<< 'DROP FUNCTION fixture.noncore_probe();'
sql "$old" <<< "ALTER ROLE fixture_reader SET session_preload_libraries='vchord';"
if sql "$old" < "$dir/b1-image-preflight.sql" > "$tmp/preflight.log" 2>&1; then
  echo "DB/role override was incorrectly admitted" >&2; exit 1
fi
grep -F 'database/role library override' "$tmp/preflight.log" >/dev/null
sql "$old" <<< 'ALTER ROLE fixture_reader RESET session_preload_libraries;'
sql "$old" < "$dir/b1-image-preflight.sql" >/dev/null
echo "Original extension/data/index/role and fail-closed preflight fixture passed"
docker exec "$old" pg_dumpall -U postgres --globals-only --no-role-passwords > "$tmp/globals.sql"
docker exec "$old" pg_dump -U postgres -Fc -d fixture > "$tmp/fixture.dump"
docker exec -u root "$old" chown postgres:postgres /rollback
docker exec -u postgres -e PGPASSWORD=synthetic-test-only "$old" \
  pg_basebackup -h localhost -U postgres -D /rollback -X stream --checkpoint=fast
docker exec -u postgres "$old" pg_verifybackup /rollback
docker stop --time 90 "$old" >/dev/null
docker rm "$old" >/dev/null
docker run -d --network none --name "$new" \
  -v "$volume:/var/lib/postgresql/data" "$image" >/dev/null
wait_for_server "$new"
[[ "$(sql "$new" <<< 'SHOW server_version_num;')" == 170012 ]]
[[ "$(sql "$new" < "$dir/minor-upgrade-verify.sql")" == "$before" ]]
[[ "$(sql "$new" <<< 'SHOW shared_preload_libraries;')" == vector,pg_stat_statements ]]
[[ "$(sql "$new" <<< "SELECT count(*) FROM pg_available_extensions WHERE name IN ('vchord','vchord_bm25','pg_tokenizer','postgis');")" == 0 ]]
sql "$new" < "$dir/b1-image-preflight.sql" >/dev/null
echo "Physical minor upgrade: extension/data/index/role parity passed"
docker run -d --network none --name "$restored" \
  -e POSTGRES_USER=restore_admin -e POSTGRES_PASSWORD=synthetic-restore-only \
  -e POSTGRES_DB=fixture "$image" >/dev/null
wait_for_server "$restored"
docker exec -i "$restored" psql -X -U restore_admin -d fixture -v ON_ERROR_STOP=1 < "$tmp/globals.sql"
docker exec -i "$restored" pg_restore -U restore_admin --exit-on-error -d fixture < "$tmp/fixture.dump"
[[ "$(sql "$restored" < "$dir/minor-upgrade-verify.sql")" == "$before" ]]
echo "Independent logical restore: extension/data/index/role parity passed"
sql "$new" <<< 'ALTER TABLE fixture.items ADD COLUMN after_upgrade integer;'
docker run -d --network none --name "$rollback" \
  -v "$backup:/var/lib/postgresql/data" "$old_image" >/dev/null
wait_for_server "$rollback"
[[ "$(sql "$rollback" <<< 'SHOW server_version_num;')" == 170011 ]]
[[ "$(sql "$rollback" < "$dir/minor-upgrade-verify.sql")" == "$before" ]]
[[ "$(sql "$rollback" <<< "SELECT count(*) FROM information_schema.columns WHERE table_schema='fixture' AND table_name='items' AND column_name='after_upgrade';")" == 0 ]]
echo "Verified pre-upgrade physical rollback snapshot passed"
