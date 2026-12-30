# Watchtower on Aether

[Argo CD](../../clusters/aether/watchtower.yaml) tracks a list of files with manual sync. Use selective sync for the restored system. The web UI and API share [watch.lucurlings.nl](https://watch.lucurlings.nl) behind Envoy and Authentik. Only members of `Watchtower Admins` have access. Keep the Docker stack stopped and retain independent copies of both archives.

| Component | Placement | Desired state |
| --- | --- | --- |
| Dedicated PostgreSQL 18 | Ryzen `aether-01` | One 170 GiB local Longhorn instance. The temporary 30 GiB claim stages the archive. |
| RabbitMQ 4.2.9 | Ryzen | One replica on the restored 2 GiB replicated volume. Only web can reach management on 15672. AMQP ingress stays blocked. |
| MinIO AIStor | i3 `aether-02` | Zero replicas. Defer the fresh store on the 22 TB disk. |
| Web/API | Ryzen | One replica. Envoy forwards to the internal Service on port 8080. Release [6976e65](https://github.com/Sublevate/Watchtower/commit/6976e6566d37c09e601d899b62b6135ff6da0180). |

PostgreSQL and the image store each have one copy. Keep independent backups. Longhorn replication of the broker cannot restore a matching database checkpoint. Confirm the current free space, including Longhorn reservations and the expected expanded database size, before creating volumes. The existing PostgreSQL cluster serving Authentik and Aveon is separate.

## Aether vault

The namespace can read through the shared store. Limit permission to create or modify ExternalSecrets in it. Prepare these items privately. The application receives a scoped S3 user and never the MinIO root account.

| Item | Fields | Purpose |
| --- | --- | --- |
| `watchtower-postgres` | `password` | New password for the dedicated `watchtower` owner |
| `watchtower-rabbitmq` | `username`, `password` | Existing broker credentials for monitoring the restored vhost |
| `watchtower-minio` | `username`, `password`, `license` | Administrator and AIStor license, deferred until object storage setup |
| `watchtower-s3` | `accessKey`, `secretKey` | Required by web at startup. Provision the matching bucket user when enabling MinIO |
| `ghcr-pull` | `username`, `password` | Account and package read token for the private Watchtower image |
| `aether-watch-oidc` | `username`, `password` | New client secret for `aether-watch`, only needed before publishing |

## Publish the restored system

1. Confirm the [database restore](postgres-recovery.md) committed and the [isolated broker inspection](rabbitmq-recovery.md) finished with zero consumers. Preserve the restored RabbitMQ node name and version. The 82 migration IDs in the December 21 dump match this web release. Skip the migrator.
2. Before merging, provision the `aether-watch-oidc` ExternalSecret in `authentik` from the [dashboard chart](../../infrastructure/configs/dashboard-access/README.md). Wait for Ready before Authentik mounts the secret. Stage only the three required web secrets, the two web ConfigMaps, the web and broker Services and the NetworkPolicies. Confirm the existing PostgreSQL secret is Ready. Keep the web and broker stopped during staging.
3. After merge, check the shared dashboard and Authentik applications. Confirm the `aether-watch` application has a single enforced binding to the standalone `Watchtower Admins` group. Assign only the owner. Check the HTTPRoute and SecurityPolicy named `dashboard-watch` are accepted and the Service reference resolves. Anonymous requests for both `/` and `/api/v1/operations/broker` must redirect to Authentik. Do not exempt any path from OIDC.
4. Manually sync only the RabbitMQ Deployment. Check the recovered queues and verify zero consumers and unacknowledged deliveries before syncing only the web Deployment. Never sync the entire app for this step. No migration, restoration, object store or consumer should start.
5. Check anonymous redirects again. Use fresh browser sessions to verify denial for a regular user and access for the owner. Check saved searches and Operations, including broker and outbox. The health endpoint alone cannot verify these dependencies. Avoid actions that change jobs, queues or images.

The scheduler, worker, compliance components, decider and FlareSolverr remain outside Argo CD. There is no public eBay callback. Reconcile queued, running, deferred and unpublished work with RabbitMQ before enabling any processing. Preserve dead letters. A published outbox entry may already be queued, consumed or dead-lettered.

## Later steps

[Prepare the HDD and enable MinIO](minio-setup.md#prepare-once) separately. Images remain unavailable until object storage is configured and the relevant objects exist. Preserve database keys for later recovery. Do not trigger repair, cleanup or re-downloads. The separate Images archive belongs to another service.

For a new web release, review the migration diff, make a recovery point and pin the same digest in the manual migrator and web image before considering a schema change.

## If recovery fails

Keep writers and consumers stopped. Preserve the USB originals and inspect the target before any retry. Do not reapply a restore to a nonempty volume or database. If any writes occurred, reconcile them before reverting to the old stack. For an access problem, stop the web Deployment and review the route and policy before restarting. Keep storage and the original broker node identity intact.
