# Nightly backups on the i3

The [nightly-backups application](../../clusters/aether/nightly-backups.yaml) owns three independent CronJobs, six NetworkPolicies and one PrometheusRule. The root application picks it up from main. Watchtower and Devstation retain their manual sync policies.

All three jobs start at **04:00 Europe/Amsterdam**. Each has a one-hour allowance for late scheduling, a five-hour execution deadline and one retry. Kubernetes prevents overlapping scheduled runs of the same job. The in-cluster destination is MinIO on aether-02, backed by `/var/mnt/storage/watchtower-minio/data` on the 22 TB HDD.

| Source | Reader | Private bucket and Aether vault item | Snapshot content |
| --- | --- | --- | --- |
| Watchtower PostgreSQL | aether-02 | `aether-watchtower-postgres` | `/watchtower.dump` from the primary |
| Shared PostgreSQL | aether-02 | `aether-shared-postgres` | One `/<database>.dump` per application database |
| Devstation | aether-01 | `aether-agent-devstation` | `/source/home` and `/source/workspaces` |

The Watchtower Job runs on `aether-02` and connects to `watchtower-postgres-rw` on port 5432. CloudNativePG routes that Service to the current primary. After the [native switchover](../../applications/watchtower/postgres-native.md), the expected source is `watchtower-postgres-2` on `aether-01` with the `local-nvme` claim. Keep the Service name so the Job follows a future primary change. The destination remains the private MinIO bucket on the i3 HDD.

The shared Job connects to `aether-postgres-rw.postgresql.svc` using the cluster CA and each app's existing owner credentials. It requires Authentik and Aveon. Umami and Bugsink join as their databases appear, even if the apps are scaled to zero. Missing credentials for a present database, a new unrecognized database or the disappearance of a previously backed-up database fail the run. Review the inventory and credentials when changing app databases. The maintenance database `postgres` and templates are excluded.

The shared dumps have independent transaction times. Recreate roles, extensions and credentials from Git and 1Password. There is no physical base backup or WAL archive here. Check the Job and repository for success. CloudNativePG's backup fields track its own backups.

[PostgreSQL 18 pg_dump](https://www.postgresql.org/docs/18/app-pgdump.html) reads the full database each night in a consistent transaction. The database owner connects over TLS. The uncompressed custom archive streams into [restic](https://restic.readthedocs.io/en/stable/040_backup.html#reading-data-from-a-command) without a dump file on the Ryzen. Devstation stays online. Its two native XFS claims mount separately and read-only. Files can change during the walk, so the two trees do not represent one instant. Unsaved editor buffers and temporary pod storage are outside the backup.

Restic encrypts, compresses and deduplicates each repository. The internal S3 endpoint uses HTTP. Separate keys limit each client to one bucket. The full database export still incurs database reads and network traffic. Devstation reuses unchanged file data. For each run, the job checks the repository and reads back the new snapshot. It decodes the database archive with pg_restore or streams the Devstation tree through the tar exporter. This checks readability. Perform a separate restore drill to test application behavior.

Only successful readbacks get the `verified` tag. The [retention step](https://restic.readthedocs.io/en/stable/060_forget.html) keeps **one** verified snapshot per database and one for the Devstation trees by default. The shared job groups snapshots by host and dump path. It reads back every archive and rechecks the inventory before it tags any of them or retires a previous copy. A failed transfer or readback leaves the previous verified copy available. A later successful run drops old candidates and prunes unused data. Interrupted pruning can leave extra storage in use. Recover only from a verified snapshot. The single generation cannot roll back a deletion once the following backup succeeds. This is a second disk in the same home. Keep separate offline copies of critical data and credentials.

## One-time setup before enabling the jobs

The nightly application auto-syncs. On an existing two-job installation, run both commands from the PR branch **before merging** to add the shared repository and `postgresql/shared-postgres-backup` Secret. Leave existing items in place.

From the repository root, use the Aether context and a trusted operator Mac with kubectl, 1Password CLI, AWS CLI v2, MinIO AIStor mc, restic 0.20.0 and Python 3.12 or newer on PATH. The MinIO administrator item is `Aether/watchtower-minio`. The CLI may prompt for approval in 1Password. Keep shell tracing off.

```bash
python3 -B infrastructure/backups/provision.py --create
python3 -B infrastructure/backups/repositories.py --stage
```

The first command verifies the HDD-backed pod and uses a temporary loopback tunnel. It creates private buckets, bucket-scoped access keys and separately generated restic passwords in tagged 1Password Secure Notes. For punctuation in admin credentials, mc uses a temporary private config, removed on normal exit. The second command initializes empty repositories and creates immutable namespace Secrets named after the jobs. The MinIO administrator credential stays off the jobs. Devstation needs no access to the cluster-wide 1Password store. Store the vault's recovery information separately.

Both commands recognize completed pairs. If a bucket, credentials or identity are inconsistent, stop and inspect before continuing. Never empty a bucket or replace a missing password to fix setup. For an existing installation, use `--stage` to recreate missing Kubernetes Secrets from the existing 1Password items and repositories. Changes to vault items do not automatically update immutable Secrets.

## First shared backup before merging

On an existing two-job installation, stage the repository first. Use Bash, Helm and Mike Farah's yq v4. Run this once before merging the shared cluster changes.

```bash
bash infrastructure/backups/shared_trial.sh --start
python3 -B infrastructure/backups/repositories.py --status
```

This creates only the two new backup NetworkPolicies and one Job on Aether. It checks every archive without pruning. Leave those policies for the nightly application to manage on merge. The trial Job remains for inspection. If it stops, review it and the policies before any retry. A successful readback is a prerequisite for the isolated restore drill below. Until Umami and Bugsink exist, select only Authentik and Aveon for that drill.

## Check the schedule and last successful backups

```bash
kubectl --context admin@aether -n argocd get application nightly-backups
kubectl --context admin@aether -n watchtower get cronjob watchtower-postgres-backup
kubectl --context admin@aether -n agent-devstation get cronjob agent-devstation-backup
kubectl --context admin@aether -n postgresql get cronjob shared-postgres-backup
kubectl --context admin@aether get pods -A -l app.kubernetes.io/part-of=nightly-backups
python3 -B infrastructure/backups/repositories.py --status
```

The last command checks the scoped keys and latest verified snapshot timestamps, including each shared database declared in CloudNativePG. It reports no snapshot until the first success. The `AetherNightlyBackupOverdue` rule flags jobs with no successful run for 30 hours. Delivery depends on Alertmanager routing. To investigate a failure, read the failed backup pod's logs. The last phase identifies the failing step. Check free space, source readiness and repository credentials. Avoid overlapping manual jobs and never unlock an active repository.

## Restore into an isolated location

Use a trusted Linux host with enough free space and restic 0.20.0. If the cluster is up, open a separate terminal on that host and keep a local tunnel open.

```bash
kubectl --context admin@aether -n watchtower port-forward --address 127.0.0.1 service/watchtower-minio 19000:9000
```

If the cluster is down, first recover the original MinIO store and keys. Use a private tunnel to that service. Keep the existing HDD data intact. The following Bash example writes sensitive files into a new private directory on the current filesystem. Use Linux root privileges for full Devstation ownership and permissions, with an appropriate credential source. Leave live applications untouched during the drill.

```bash
(
  set +x
  set -euo pipefail
  umask 077
  out=$(mktemp -d "$PWD/aether-restore.XXXXXXXX")
  echo "Restore directory $out"
  for source in watchtower-postgres agent-devstation shared-postgres; do
    bucket="aether-$source"
    AWS_ACCESS_KEY_ID=$(op read --no-newline "op://Aether/$bucket/accessKey")
    AWS_SECRET_ACCESS_KEY=$(op read --no-newline "op://Aether/$bucket/secretKey")
    RESTIC_PASSWORD=$(op read --no-newline "op://Aether/$bucket/password")
    export AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY RESTIC_PASSWORD
    export AWS_DEFAULT_REGION=us-east-1 AWS_EC2_METADATA_DISABLED=true
    export RESTIC_REPOSITORY="s3:http://127.0.0.1:19000/$bucket"
    restic snapshots --host "$source" --tag verified
    if [ "$source" = shared-postgres ]; then
      # Select the databases expected at the recovery point.
      for db in authentik aveon umami bugsink; do
        restic restore latest --host "$source" --tag verified --path "/$db.dump" \
          --verify --target "$out/$source"
        pg_restore --list "$out/$source/$db.dump" > "$out/$db.toc"
      done
    else
      restic restore latest --host "$source" --tag verified --verify --target "$out/$source"
    fi
  done
  pg_restore --list "$out/watchtower-postgres/watchtower.dump" > "$out/toc"
)
```

For each PostgreSQL dump, provision a separate empty PostgreSQL 18 database owned by the test role, with the same extensions installed. Review the table of contents and omit extension creation and extension comment entries already supplied by CloudNativePG. Restore into the test database with `pg_restore --exit-on-error --single-transaction --no-owner --no-acl` and a reviewed list. Verify migration history, row counts and application reads. The historical December restore Job pins a different archive and checksum. Keep production workers and the scheduler stopped during a real restore and reconcile RabbitMQ separately before admitting work.

Inspect `agent-devstation/source/home` and `agent-devstation/source/workspaces` independently. Preserve numeric owners, modes, links and extended attributes. Test on empty volumes. Stop the editor before replacing live state, preserve both prior claims and verify each mount before restarting.

These jobs exclude RabbitMQ, media, database roles, WAL and etcd. Backup credentials permit deletion within their respective buckets. The i3 copy alone cannot protect against administrator compromise, HDD failure or loss of the site.
