# Run in Bash. Only the database clients need their respective owner passwords.
set -euo pipefail
umask 077
export PATH="/tools:/usr/lib/postgresql/18/bin:$PATH"
case "$KEEP_LAST" in 1|2|7) ;; *) exit 2 ;; esac
test "$BACKUP_SOURCE" = shared-postgres
test "$PGHOST" = aether-postgres-rw.postgresql.svc
test "$PGSSLMODE" = verify-full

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

restic snapshots --host "$BACKUP_SOURCE" --tag verified --json > "$TMPDIR/prior"

inventory() {
  local password
  password=$(cat /pg/authentik)
  test -n "$password"
  PGPASSWORD="$password" psql -XAtw -U authentik -d authentik -v ON_ERROR_STOP=1 -c "
    SELECT CASE WHEN datname IN ('authentik','aveon','bugsink','umami')
                THEN datname ELSE 'unsupported' END
      FROM pg_database
     WHERE NOT datistemplate AND datname <> 'postgres'
     ORDER BY datname"
}

phase "Checking shared database inventory"
inventory > "$TMPDIR/dbs"
if grep -Fxq unsupported "$TMPDIR/dbs"; then
  phase "Unexpected database, review the shared backup inventory"
  exit 1
fi
for db in authentik aveon bugsink umami; do
  if grep -Fxq "$db" "$TMPDIR/dbs"; then
    test -s "/pg/$db"
  elif [ "$db" = authentik ] || [ "$db" = aveon ] || grep -Fq "\"/$db.dump\"" "$TMPDIR/prior"; then
    phase "Missing expected database $db"
    exit 1
  fi
done

: > "$TMPDIR/pending"
while read -r db; do
  case "$db" in
    authentik|aveon|bugsink|umami) ;;
    *) exit 1 ;;
  esac
  phase "Checking primary and owner for $db"
  password=$(cat "/pg/$db")
  test -n "$password"
  result=$(PGPASSWORD="$password" psql -XAtw -U "$db" -d "$db" -v ON_ERROR_STOP=1 -c "
    SELECT NOT pg_is_in_recovery() AND current_user = current_database()
      AND pg_get_userbyid(datdba) = current_user
    FROM pg_database WHERE datname = current_database()")
  unset password
  test "$result" = t
  phase "Streaming $db"
  restic backup --host "$BACKUP_SOURCE" --tag candidate --quiet --json \
    --stdin-filename "$db.dump" --stdin-from-command -- \
    /bin/bash -ec '
      PGPASSWORD=$(cat "/pg/$1")
      export PGPASSWORD
      exec pg_dump --no-password --format=custom --compress=none --lock-wait-timeout=60s \
        --username="$1" --dbname="$1"
    ' dump "$db" > "$TMPDIR/summary"
  grep -Eq '"total_bytes_processed":[1-9]' "$TMPDIR/summary"
  id=$(sed -n 's/^.*"snapshot_id":"\([0-9a-f]*\)".*$/\1/p' "$TMPDIR/summary")
  [[ "$id" =~ ^[0-9a-f]{64}$ ]]
  printf '%s %s\n' "$db" "$id" >> "$TMPDIR/pending"
done < "$TMPDIR/dbs"

phase "Checking repository and all shared archives"
test -s "$TMPDIR/pending"
restic check --quiet
while read -r db id; do
  phase "Reading back $db"
  restic dump "$id" "/$db.dump" | pg_restore --exit-on-error --file=/dev/null
done < "$TMPDIR/pending"
inventory > "$TMPDIR/after"
before=$(cat "$TMPDIR/dbs")
after=$(cat "$TMPDIR/after")
test "$before" = "$after"

phase "Marking verified snapshots"
while read -r db id; do
  restic tag --quiet --set verified "$id"
  restic snapshots --host "$BACKUP_SOURCE" --path "/$db.dump" --tag verified --latest 1 \
    --json > "$TMPDIR/latest"
  grep -Fq "\"original\":\"$id\"" "$TMPDIR/latest"
done < "$TMPDIR/pending"

if [ "${INITIAL_TRIAL:-}" = yes ]; then
  phase "Trial verified without retention"
  exit 0
fi

# Retire only old candidates seen at startup, after this run has passed.
phase "Applying retention"
if grep -q '"id":' "$TMPDIR/old"; then
  grep -Eo '"id":"[0-9a-f]{64}"' "$TMPDIR/old" | cut -d '"' -f 4 > "$TMPDIR/retire"
  while read -r old; do
    restic forget --quiet "$old"
  done < "$TMPDIR/retire"
fi
restic forget --host "$BACKUP_SOURCE" --tag verified --group-by host,paths \
  --keep-last "$KEEP_LAST" --quiet
restic prune --quiet --max-repack-size 2G
phase "Backup verified and retention complete"
