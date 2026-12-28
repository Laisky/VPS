#!/usr/bin/env bash
# Native synthetic base backup + WAL recovery, no external endpoint or real data.
set -Eeuo pipefail
image="$1"
suffix="$$-$RANDOM"
source="pg-pitr-source-$suffix"
replay="pg-pitr-replay-$suffix"
data="pg-pitr-data-$suffix"
base="pg-pitr-base-$suffix"
wal="pg-pitr-wal-$suffix"
cleanup() {
  docker rm -fv "$source" "$replay" >/dev/null 2>&1 || true
  docker volume rm "$data" "$base" "$wal" >/dev/null 2>&1 || true
}
trap cleanup EXIT
ready() {
  for _ in $(seq 1 90); do
    if docker exec "$1" pg_isready -h localhost -U postgres -d fixture >/dev/null 2>&1; then return; fi
    if [[ "$(docker inspect -f '{{.State.Running}}' "$1")" != true ]]; then break; fi
    sleep 1
  done
  docker logs "$1"
  return 1
}
sql() { docker exec -i "$1" psql -X -U postgres -d fixture -v ON_ERROR_STOP=1 -Atq; }
for volume in "$data" "$base" "$wal"; do docker volume create "$volume" >/dev/null; done
docker run -d --network none --name "$source" -e POSTGRES_PASSWORD=synthetic-pitr-only \
  -e POSTGRES_DB=fixture -v "$data:/var/lib/postgresql/data" -v "$base:/base" -v "$wal:/archive" \
  "$image" -c archive_mode=on -c "archive_command=test ! -f /archive/%f && cp %p /archive/%f.tmp && mv /archive/%f.tmp /archive/%f" >/dev/null
ready "$source"
docker exec -u root "$source" chown postgres:postgres /archive /base
sql "$source" <<'SQL'
CREATE EXTENSION vector;
CREATE EXTENSION pgcrypto;
CREATE TABLE pitr_probe(id integer PRIMARY KEY, payload text, embedding vector(3));
INSERT INTO pitr_probe VALUES (1,'before backup','[1,2,3]');
SQL
docker exec -u postgres -e PGPASSWORD=synthetic-pitr-only "$source" \
  pg_basebackup -h localhost -U postgres -D /base -X stream --checkpoint=fast
docker exec -u postgres "$source" pg_verifybackup /base
sql "$source" <<'SQL'
INSERT INTO pitr_probe VALUES (2,'before recovery target','[2,3,4]');
SELECT pg_create_restore_point('vps_fixture_target');
INSERT INTO pitr_probe VALUES (3,'after recovery target','[3,4,5]');
SQL
segment="$(sql "$source" <<< 'SELECT pg_walfile_name(pg_current_wal_lsn());')"
sql "$source" <<< 'SELECT pg_switch_wal();' >/dev/null
for _ in $(seq 1 90); do
  if docker exec "$source" test -f "/archive/$segment"; then break; fi
  sleep 1
done
docker exec "$source" test -f "/archive/$segment"
docker exec -u postgres "$source" sh -c 'touch /base/recovery.signal'
docker stop --time 90 "$source" >/dev/null
docker run -d --network none --name "$replay" -v "$base:/var/lib/postgresql/data" -v "$wal:/archive:ro" \
  "$image" -c archive_mode=off -c "restore_command=cp /archive/%f %p" \
  -c recovery_target_name=vps_fixture_target -c recovery_target_action=promote >/dev/null
ready "$replay"
for _ in $(seq 1 90); do
  if [[ "$(sql "$replay" <<< 'SELECT pg_is_in_recovery();')" == f ]]; then break; fi
  sleep 1
done
[[ "$(sql "$replay" <<< 'SELECT pg_is_in_recovery();')" == f ]]
[[ "$(sql "$replay" <<< 'SELECT string_agg(id::text,$$,$$ ORDER BY id) FROM pitr_probe;')" == 1,2 ]]
[[ "$(sql "$replay" <<< "SELECT id FROM pitr_probe ORDER BY embedding <-> '[2,3,4]' LIMIT 1;")" == 2 ]]
[[ -n "$(sql "$replay" <<< "SELECT encode(digest('probe','sha256'),'hex');")" ]]
echo "Native PITR: pre-target row retained, post-target row excluded, required vector and pgcrypto behavior preserved"
