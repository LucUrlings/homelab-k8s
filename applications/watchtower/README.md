# Watchtower on Aether

[Argo CD](../../clusters/aether/watchtower.yaml) tracks a list of files with manual sync. The first full sync brings up the database and creates storage, credentials, policies and three stopped Deployments. There is no public route. Keep the existing Docker stack stopped and retain independent copies of both archives.

| Component | Placement | Initial state |
| --- | --- | --- |
| Dedicated PostgreSQL 18 | Ryzen `aether-01` | One 170 GiB local Longhorn instance. A temporary 30 GiB local PVC stages the archive. |
| RabbitMQ 4.2.9 | Ryzen | Zero replicas, 2 GiB replicated Longhorn claim, no network clients |
| MinIO AIStor | i3 `aether-02` | Zero replicas, fresh directory on the 22 TB disk. Only S3 port 9000 on the private Service. |
| Web/API | Ryzen | Zero replicas, private port 8080. Release [6976e65](https://github.com/Sublevate/Watchtower/commit/6976e6566d37c09e601d899b62b6135ff6da0180). |

PostgreSQL and the image store each have one copy. Keep independent backups. Longhorn replication of the broker cannot restore a matching database checkpoint. Confirm the current free space, including Longhorn reservations and the expected expanded database size, before creating volumes. The existing PostgreSQL cluster serving Authentik and Aveon is separate.

## Aether vault

The namespace can read through the shared store. Limit permission to create or modify ExternalSecrets in it. Prepare these items privately. The application receives a scoped S3 user and never the MinIO root account.

| Item | Fields | Purpose |
| --- | --- | --- |
| `watchtower-postgres` | `password` | New password for the dedicated `watchtower` owner |
| `watchtower-rabbitmq` | `username`, `password` | Existing broker credentials for monitoring the restored vhost |
| `watchtower-minio` | `username`, `password`, `license` | New administrator and valid AIStor license contents |
| `watchtower-s3` | `accessKey`, `secretKey` | Separate new bucket user, also created in MinIO |
| `ghcr-pull` | `username`, `password` | Account and package read token for the private Watchtower image |
| `aether-watch-oidc` | `password` | New client secret for `aether-watch`, only needed before publishing |

## Recovery order

1. Check the [HDD and prepare the directory](minio-setup.md#prepare-once). Sync the ExternalSecrets in Argo CD and verify they are Ready. Sync the rest of Watchtower without pruning. Leave all three Deployments at zero. Never apply the entire directory recursively.
2. [Restore PostgreSQL](postgres-recovery.md) from the USB. Compare the public table and migration counts, saved searches, active jobs and unpublished outbox. The 82 migration IDs in the December 21 dump match this web release. Skip the migrator. For a later release, review the migration diff, make a recovery point and pin the same digest in the manual migrator and web image before considering a schema change.
3. [Restore RabbitMQ](rabbitmq-recovery.md) from the same backup. Test the broker in isolation and stop it again. Keep all 18 historical node directories. Only the original active hostname serves the current queues. Starting a broker can expire messages even with no consumers.
4. Reconcile the broker and database before resuming work. A published outbox entry may already be queued, consumed or dead-lettered. Unpublished entries can still be dispatched later. Compare ready, unacknowledged, failed and pending work by queue with the database and source records. Capture discrepancies and investigate privately. Never assume equal totals, purge queues, replay the whole outbox or mark pending jobs complete to force a match.
5. [Start only MinIO and create the bucket](minio-setup.md#bring-up-only-minio). Keep existing database keys for later object recovery. The unrelated Images archive stays out of this deployment.
6. After the broker check, replace its recovery label as described in the guide. Start one broker and one web replica in Git, sync manually and check the private API below. The management policy allows the web pod to reach TCP 15672. AMQP remains blocked. The UI can mutate data. Avoid actions that change jobs, queues or images.

The scheduler, worker, compliance components, decider and FlareSolverr are excluded from Argo CD. Manual manifests and exposure values also stay outside that list. Revisit image versions, permissions, policies, resource needs and the worker changes before enabling any of them. There is no public eBay callback.

## Private web checks

`/health` alone does not test the database, object store or broker. Use a loopback tunnel and a second terminal. Stop on any failed read. Review the Operations page privately and confirm there are no consumers. Keep the tunnel on localhost since the app relies on the gateway for authentication.

```sh
kubectl -n watchtower rollout status deployment/watchtower-web --timeout=6m &&
kubectl -n watchtower port-forward --address 127.0.0.1 svc/watchtower-web 18080:8080
```

```sh
for endpoint in health api/v1/marketplace/searches api/v1/operations/outbox api/v1/operations/broker; do
  curl -q -fsS --max-time 30 -o /dev/null -w "$endpoint %{http_code}\n" "http://127.0.0.1:18080/$endpoint" || break
done
```

## Public sign-in later

[The staged dashboard values](exposure/dashboard-values.yaml) preview the shared Authentik and Envoy configuration. Do not apply the rendered preview directly. Provision only the OIDC ExternalSecret first. Add the `watch` entry to the dashboard chart and mount `aether-watch-oidc` in Authentik in a separate reviewed change. Assign only the intended owner to `Watchtower Admins`. Verify an anonymous redirect, denial for a regular account and successful owner access at [watch.lucurlings.nl](https://watch.lucurlings.nl). No database, console, object or queue endpoint needs its own route.

## If recovery fails

Keep writers and consumers stopped. Preserve the USB originals and inspect the target before any retry. Do not reapply a restore to a nonempty volume or database. If any writes occurred, reconcile them before reverting to the old stack. For an access problem, stop the web Deployment and revert the separate publishing change. Keep storage and the original broker node identity intact.
