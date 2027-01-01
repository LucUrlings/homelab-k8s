# Run in Bash (PostgreSQL) or BusyBox ash (Devstation).
set -eu
set -o pipefail
umask 077
export PATH="/tools:/usr/lib/postgresql/18/bin:$PATH"
case "$KEEP_LAST" in 1|2|7) ;; *) exit 2 ;; esac
case "$BACKUP_SOURCE" in watchtower-postgres|agent-devstation) ;; *) exit 2 ;; esac

phase() {
  printf '%s %s\n' "$BACKUP_SOURCE" "$1"
}
# Error output from the clients can include file names and database values.
trap 'result=$?; if [ "$result" -ne 0 ]; then echo "Backup stopped during the last phase (exit $result). Check repository and source status."; fi' EXIT
exec 2>"$TMPDIR/diagnostics"
phase "Checking repository"
restic cat config > "$TMPDIR/config"
grep -Fq "$EXPECTED_REPOSITORY_ID" "$TMPDIR/config"
test "$(printf %s "$EXPECTED_REPOSITORY_ID" | wc -c)" -eq 64
restic snapshots --host "$BACKUP_SOURCE" --tag candidate --json > "$TMPDIR/old"

if [ "$BACKUP_SOURCE" = watchtower-postgres ]; then
  phase "Checking the primary and streaming a custom PostgreSQL archive"
  test "$(psql -XAtw -v ON_ERROR_STOP=1 -c "
    SELECT current_database() = 'watchtower' AND current_user = 'watchtower'
      AND NOT pg_is_in_recovery() AND to_regclass('public.background_jobs') IS NOT NULL
      AND EXISTS (SELECT 1 FROM public.marketplace_listings LIMIT 1)")" = t
  restic backup --host "$BACKUP_SOURCE" --tag candidate --quiet --json \
    --stdin-filename watchtower.dump --stdin-from-command -- \
    pg_dump --no-password --format=custom --compress=none --lock-wait-timeout=60s \
    --dbname=watchtower > "$TMPDIR/summary"
else
  phase "Checking both read-only XFS mounts and backing up the live trees"
  for dir in /source/home /source/workspaces; do
    awk -v dir="$dir" '$5 == dir && $6 ~ /^ro(,|$)/ && / - xfs / {ok=1} END {exit !ok}' /proc/self/mountinfo
    ls -A "$dir" > "$TMPDIR/entries"
    test -s "$TMPDIR/entries"
  done
  restic backup --host "$BACKUP_SOURCE" --tag candidate --quiet --json \
    --read-concurrency 1 --one-file-system /source/home /source/workspaces > "$TMPDIR/summary"
fi

phase "Checking snapshot identity, repository and full readback"
grep -Eq '"total_bytes_processed":[1-9]' "$TMPDIR/summary"
id=$(sed -n 's/^.*"snapshot_id":"\([0-9a-f]*\)".*$/\1/p' "$TMPDIR/summary")
test "$(printf %s "$id" | wc -c)" -eq 64
restic check --quiet
if [ "$BACKUP_SOURCE" = watchtower-postgres ]; then
  restic dump "$id" /watchtower.dump | pg_restore --exit-on-error --file=/dev/null
else
  restic dump "$id" / > /dev/null
fi

phase "Marking the verified snapshot"
restic tag --quiet --set verified "$id"
restic snapshots --host "$BACKUP_SOURCE" --tag verified --group-by host --latest 1 \
  --json > "$TMPDIR/latest"
grep -Fq "\"original\":\"$id\"" "$TMPDIR/latest"

# Retire only old candidates seen at startup, after this run has passed.
phase "Applying retention"
if grep -q '"id":' "$TMPDIR/old"; then
  grep -Eo '"id":"[0-9a-f]{64}"' "$TMPDIR/old" | cut -d '"' -f 4 > "$TMPDIR/retire"
  while read -r old; do
    restic forget --quiet "$old"
  done < "$TMPDIR/retire"
fi
restic forget --host "$BACKUP_SOURCE" --tag verified --group-by host \
  --keep-last "$KEEP_LAST" --quiet
restic prune --quiet --max-repack-size 2G
phase "Backup verified and retention complete"
