# Watchtower migration

This is the Sublevate application. Leave all nine Deployments at zero during recovery. The root manifests create a 2 GiB Longhorn claim for RabbitMQ, service names, configuration and secret references. Keep Argo CD directory recursion off. Neither `manual/` nor `exposure/` belongs in the initial sync.

## Before the first start

* Keep the original hosts and media intact. Verify the encrypted parts, checksums and decryption key, then rehearse recovery on copies. A completed upload or a subset of downloaded objects cannot establish completeness. The cancelled MinIO ZIP is unusable.
* Check the actual Docker image digests, environment overrides, bucket, hostname, client URLs, service UIDs and supported AIStor license. Pin any remaining mutable images. Use one application digest for the API, worker, scheduler and migrator. Keep the web dashboard behind an Authentik admin policy. The API relies on its reverse proxy for login. The web and compliance pods accept inbound traffic only from the labeled Envoy proxies on TCP 8080.
* Pause the old scheduler and all writers for final copies. Record database counts, object counts and hashes, RabbitMQ vhosts, durable queue depths and consumers. Preserve any external encryption keys separately. Keep the three stores at one cutover point.
* Review capacity. PostgreSQL uses two independent 150 GiB local claims on distinct nodes. The estimate starts from a roughly 100 GiB Docker volume. Budget extra space outside these claims for the dump, restore rehearsal and growth. RabbitMQ has two Longhorn copies when the cluster uses its current default. Replication alone cannot recover deleted data.

## 1Password

Use these item names and field names in the vault behind the `onepassword` ClusterSecretStore. Allow the `watchtower` namespace. The Secret values stay outside Git.

| Item | Fields | Purpose |
| --- | --- | --- |
| `ghcr-pull` | `username`, `password` | GHCR credentials with package read access |
| `watchtower-postgres` | `password` | New database owner `watchtower`. The app uses the CNPG read/write service. |
| `watchtower-rabbitmq` | `username`, `password` | Existing broker account with AMQP and required management permissions |
| `watchtower-s3` | `endpoint`, `bucket`, `useSsl`, `accessKey`, `secretKey` | Existing media bucket and scoped application key. Use a host and port without a scheme and a string boolean. Prefer TLS for external storage. |
| `watchtower-minio` | `username`, `password`, `license` | Local AIStor option only. Preserve the restored deployment's credentials and license file contents. |
| `watchtower-sentry` | `dsn` | Optional reporting |
| `watchtower-push` | `publicKey`, `privateKey`, `subject` | Preserve existing Web Push keys for active subscriptions |
| `watchtower-decider` | `apiKey` | Restore if the decider is used |
| `watchtower-ebay` | `clientId`, `clientSecret` | Required for signature checks in the compliance worker and for the main application when eBay is enabled |
| `watchtower-ebay-webhook` | `endpoint`, `verificationToken` | Required by the compliance API, including the exact registered callback URL |

Copy only the required ExternalSecret documents from `manual/integrations.yaml` into a top-level YAML file. Verify their Ready conditions with `kubectl get externalsecrets -n watchtower`. Restart affected pods after credentials change. External Secrets does not rotate existing database roles or broker accounts.

## Restore in order

1. **Database.** Move `manual/postgres.yaml` into this directory by Git after approving the space and verifying the owner secret. Wait for both CNPG instances to be Ready. Recover the stopped PostgreSQL 18 data directory from a writable copy using the matching PostgreSQL image and volume layout on an isolated host. Export the application database with `pg_dump -Fc`. Restore into the dedicated empty `watchtower` database as its owner with `pg_restore --exit-on-error --no-owner --no-acl`. Have the database administrator prepare `pg_stat_statements` and reconcile any privileged extension entries in the dump. Check extension loading, table counts, sequence values, ownership and standby replay. Preserve a verified pre-migration backup.
2. **Queues.** Restore the entire stopped `watchtower-rabbitmq-data` volume to the root of the RabbitMQ claim, including the hidden Erlang cookie, file modes and original ownership. Verify UID 100 and GID 101. Set the pod hostname in `rabbitmq.yaml` to the exact original short name from the restored `mnesia/rabbit@<hostname>` directory. The init container blocks an empty claim. Start one broker only, then confirm the account, permissions, queues and message counts before any consumers run. Default credentials only bootstrap a fresh store. See [RabbitMQ recovery requirements](https://www.rabbitmq.com/docs/backup).
3. **Objects.** Choose one option below. Verify source and target inventories and read representative objects with the application key before migrating. Grant only the bucket and object permissions the application needs. It can try to create a missing bucket, so withhold bucket creation privileges to catch a mistyped bucket name.
4. **Schema.** Run the one-time Job below from this directory after reconciling the application version with the restored schema. Review its output privately and stop on failure. There is no automatic retry or synchronization hook.
5. **Application.** Change replicas through Git in stages. Start the private helpers and check memory and model downloads. The headless `decider` and `watchtower-decider` names preserve Compose discovery without guessing a port. Check its actual endpoint and application settings. Bring up one web pod and verify it locally. Then start one worker and the scheduler last, after confirming the old processes remain stopped. Compare health, object reads and queue movement against the source.
6. **Optional integrations.** eBay defaults to Sandbox and the main application integration is disabled. Compare these settings to the source before cutover. Choose the same eBay environment for the application, compliance API and worker. The API needs the registered HTTPS endpoint and matching verification token. The worker needs the eBay client ID and secret to verify signatures. Test the exact callback path `/api/v1/marketplace/ebay/account-deletion` against its own backend. Verify that every other path requires the Authentik admin group and that a request from a different namespace cannot reach the web Service directly. Never publish broker management, database, object console or helper ports.

```sh
kubectl create -f manual/migrate.yaml
kubectl -n watchtower wait --for=condition=complete job/watchtower-migrator --timeout=30m
kubectl -n watchtower logs job/watchtower-migrator
```

Once the web Deployment is running, use `kubectl -n watchtower port-forward svc/watchtower-web 8080:8080` and inspect `http://localhost:8080/health`.

## Object storage options

* **External MinIO.** Leave `manual/minio.yaml` and `manual/objects.yaml` untouched. Set the S3 fields to the reachable object API. Verify TLS trust, bucket policy and connectivity from a pod. No media NFS mount is needed.
* **Local AIStor.** Only use a supported, directly attached disk on a single verified node. Prepare a new directory at `/var/mnt/watchtower-s3/restore-01` on that disk. Restore into its `data/` child using a supported procedure on a separate recovery copy. Never point the PV at the original HDD, an NFS export or an empty directory on the system disk. Verify the filesystem, licensing, on-disk format, ownership (proposed 65534:65534), free space and object integrity. Adjust the provisional 1 TiB PV and claim sizes together before binding. The declared capacity does not enforce a quota. Label only the selected node `storage.lucurlings.nl/watchtower=true`. Create the sibling marker `.restore-verified` only after recovery checks pass. Move both manifests into the top level, confirm the claim binds, and set MinIO replicas to one. The marker belongs alongside the restored data directory, outside the bucket store. The local API endpoint is `watchtower-minio:9000` with `useSsl` set to `false`. This option depends on that node and disk.

## Rollback

Stop the new scheduler, workers and API before restoring old traffic. If new writes or queue deliveries occurred, reconcile the database, objects and broker first. Keep both sets of data and prevent simultaneous writers. Review backup and restore automation separately before relying on this setup.

## Release controls

The parent app tracks `main`. This child requires a manual sync and reads only top-level YAML. Review the diff before syncing, including resources that can be created while replicas are zero. Sync again after each intentional change in Git. Leave automatic pruning off during recovery.

Review the shared application prerequisites before the first sync. This namespace needs the `onepassword` store. Check the ExternalSecret conditions before starting a workload.

### Optional administrator access

**Hold this route.** The current dashboard chart removes app cookies and authorization headers. Apps with their own session cookies can lose sign-in. Test session handling privately and resolve any conflicts before adding a listener. Never forward Envoy identity tokens to an app to work around this.

The files under `exposure/` are inputs for a later Git change. Keep them out of the application sync. Do not apply these two fragments as standalone resources.

1. Complete private testing. The proposed URL is `https://watch.lucurlings.nl`. Follow the [dashboard access guide](../../infrastructure/configs/dashboard-access/README.md) using the `aether-watch-oidc` vault item and `aether-watch` client ID. Add the Secret name under Authentik's `blueprints.secrets` when the generated Secret is ready.
2. Append `exposure/listener.yaml` as one item in the Envoy listener list. Merge `exposure/dashboard-values.yaml` into the dashboard chart's `values.yaml`, preserving other entries. Render the chart before committing. Verify the deny policy and `authentik Admins` binding. Keep native access controls on. The dashboard chart strips Authorization and Cookie headers. Confirm browser sessions and API calls still work in staging before publishing.
3. Verify anonymous traffic redirects, a regular account is denied, and an administrator reaches only the intended service. Use cluster DNS for integrations. No shared header or query-string bypass is configured.

### Optional public eBay callback

`exposure/ebay-callback.yaml` is a separate, deliberately public exception on the protected listener. It requires the `admin-watch` listener and its default deny policy above. Leave it out until the registered endpoint, webhook verification, credentials, worker signature checks and queue processing are tested. This exception permits GET and POST to just the exact account-deletion path on a separate backend. Keep the route and policy under trusted admin control. Check a near-match, other methods, the site root and unverified requests. The web app must never accept unauthenticated public requests. Never publish the broker or object console.
