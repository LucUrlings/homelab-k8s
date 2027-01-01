# Historical December restore from USB

> These commands refer to the original Longhorn instance and a specific December archive. Do not run them against the native installation. Use the [current storage runbook](postgres-native.md) and [nightly backup restore instructions](../../infrastructure/backups/README.md#restore-into-an-isolated-location).

Run from `applications/watchtower` once the dedicated `watchtower-postgres` cluster is ready. Keep the web app, scheduler, workers and migrator stopped. The December 21 backup uses PostgreSQL 18.4 custom format 1.16-0. The destination uses PostgreSQL 18.7. Read the trusted archive and its original `SHA256SUMS` directly from the USB disk. The Mac needs no second copy. The compressed archive is about 22.5 GiB. The source was at least 100 GiB on disk. The 170 GiB data volume leaves room beyond the last known lower bound, but the expanded size is uncertain. Reserve room for indexes, WAL and expansion in addition to the 30 GiB staging claim. Monitor free space throughout the restore.

## Confirm the only PostgreSQL copy is on the Ryzen

Require one CNPG instance and one Longhorn replica on `aether-01`. Stop if any check fails or returns no matching object. Never substitute the replicated storage class for either the database or the staging volume.

```sh
(
  set -euo pipefail
  test "$(kubectl config current-context)" = admin@aether
  kubectl -n watchtower get cluster.postgresql.cnpg.io watchtower-postgres -o json | jq -e '
    .spec.instances==1 and .status.readyInstances==1 and
    .spec.affinity.nodeSelector["kubernetes.io/hostname"]=="aether-01" and
    .spec.storage.storageClass=="longhorn-local"'
  volume=$(kubectl -n watchtower get pvc watchtower-postgres-1 -o json | jq -er '
    select(.spec.storageClassName=="longhorn-local" and .status.phase=="Bound") | .spec.volumeName')
  kubectl -n longhorn-system get volumes.longhorn.io "$volume" -o json | jq -e '
    {copies:.spec.numberOfReplicas,locality:.spec.dataLocality,node:.status.currentNodeID,health:.status.robustness} |
    select(.copies==1 and .locality=="strict-local" and .node=="aether-01" and .health=="healthy")'
  kubectl -n longhorn-system get replicas.longhorn.io -o json | jq -e --arg v "$volume" '
    [.items[] | select(.spec.volumeName==$v) | .spec.nodeID] | select(.==["aether-01"])'
)
```

## Stage the archive

Adjust `BACKUP` if the USB mount changes. This checks the selected entry before creating the 30 GiB temporary volume. The upload pod has no database credentials. Keep the disk mounted and the terminal connected until the upload completes.

```bash
BACKUP=/Volumes/backup/Aether
(
  set -euo pipefail
  test "$(kubectl config current-context)" = admin@aether
  test -n "${BACKUP:?Set BACKUP to the local backup directory}"
  digest=$(awk '$2 == "databases/watchtower.dump" {print $1; n++} END {if(n!=1) exit 1}' "$BACKUP/SHA256SUMS")
  test "$digest" = b1aa5761b2837b5066995db43dc1d1f367970752e7c036382fc3b130d147aca5
  (cd "$BACKUP" && printf '%s  databases/watchtower.dump\n' "$digest" | shasum -a 256 -c -)
  kubectl -n watchtower wait --for=condition=Ready cluster.postgresql.cnpg.io/watchtower-postgres --timeout=5m
  kubectl get storageclass longhorn-local -o json | jq -e '
    .parameters.numberOfReplicas=="1" and .parameters.dataLocality=="strict-local" and
    .volumeBindingMode=="WaitForFirstConsumer"'
  kubectl create -f manual/pg-stage.yaml
  kubectl -n watchtower wait --for=condition=Ready pod/watchtower-pg-stage --timeout=5m
  kubectl -n watchtower exec -i watchtower-pg-stage -- sh -ec '
    umask 077
    test ! -e watchtower.dump
    cat > archive.part
    actual=$(sha256sum archive.part)
    test "$actual" = "$1  archive.part"
    printf "%s\n" "$1" > expected.sha256
    mv archive.part watchtower.dump
    echo "Staged archive verified"
  ' sh "$digest" < "$BACKUP/databases/watchtower.dump"
  kubectl -n watchtower delete pod watchtower-pg-stage --wait=true --timeout=3m
)
```

If interrupted, inspect the staging pod and claim before continuing. For a partial upload, repeat the block with the existing pod, omitting `kubectl create`. Never overwrite a verified archive. Once verified, delete only the upload pod before starting the restore.

## Restore once

The Job checks the checksum again, requires an empty database owned by the application role and excludes the extension and comment for CNPG's preinstalled `pg_stat_statements`. It runs [pg_restore](https://www.postgresql.org/docs/18/app-pgrestore.html) in one transaction without source ownership or grants. The Job continues if you disconnect. It has no automatic retry.

```bash
test "$(kubectl config current-context)" = admin@aether &&
kubectl -n watchtower wait --for=delete pod/watchtower-pg-stage --timeout=30s &&
kubectl create -f manual/pg-restore.yaml
```

```bash
kubectl -n watchtower get job watchtower-pg-restore
kubectl -n watchtower logs job/watchtower-pg-restore
kubectl -n watchtower get pvc
```

Stop on failure and inspect the target before another attempt. A lost connection can leave the outcome unknown. The restore omits raw PostgreSQL errors from pod logs because COPY failures may contain private records.

## Verify before any migration

Wait for the Job to show `Complete`, then compare counts and sequence positions against the source inventory. The December 21 archive has 120 public tables and 82 EF migrations through `20261210211500_ExcludeTypeBListings`. Check the database footprint and confirm the server collects statement statistics. Review job, outbox and notification counts before starting any producers or consumers.

```bash
kubectl -n watchtower wait --for=condition=Complete job/watchtower-pg-restore --timeout=30s &&
kubectl -n watchtower exec -i watchtower-postgres-1 -c postgres -- \
  psql -X -v ON_ERROR_STOP=1 -d watchtower <<'SQL'
SELECT pg_size_pretty(pg_database_size(current_database())) AS database_size;
SELECT count(*) AS public_tables FROM pg_tables WHERE schemaname = 'public';
SELECT count(*) AS migrations, max(migration_id) AS latest FROM public."__EFMigrationsHistory";
SELECT count(*) AS listings FROM public.marketplace_listings;
SELECT count(*) AS saved_searches FROM public.saved_searches;
SELECT tableowner, count(*) FROM pg_tables WHERE schemaname='public' GROUP BY tableowner;
SELECT sequencename, last_value FROM pg_sequences WHERE schemaname='public' ORDER BY 1;
SELECT count(*) AS statement_entries FROM pg_stat_statements;
SELECT job_type, status, count(*) FROM public.background_jobs GROUP BY 1,2 ORDER BY 1,2;
SELECT routing_key, count(*) AS unpublished FROM public.outbox_messages
WHERE published_at IS NULL GROUP BY 1 ORDER BY 1;
SELECT queue_key, paused FROM public.worker_queue_policies ORDER BY 1;
SELECT status, count(*) FROM public.notification_deliveries GROUP BY 1 ORDER BY 1;
SQL
```

Keep the archive and verified recovery point until the application is accepted. The staging claim is temporary. Its `longhorn-local` reclaim policy retains the backing volume after claim deletion, so plan separate cleanup of that volume after verifying its identity.
