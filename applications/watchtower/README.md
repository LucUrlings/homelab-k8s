# Watchtower on Aether

[Watchtower](https://watch.lucurlings.nl) uses the existing Envoy and Authentik route for `Watchtower Admins`. The [manual Argo CD Application](../../clusters/aether/watchtower.yaml) combines the upstream Helm chart with a Git directory of Aether resources. Use the same Application and release name so the web Service, Deployment and network policy selectors keep their identities.

| Owner | Resources |
| --- | --- |
| [Pinned Watchtower chart](../../clusters/aether/watchtower.yaml) | Web, migration hook, scheduler, four worker roles and both eBay compliance workloads on the Ryzen. One FlareSolverr pod can run on any eligible node |
| Aether | One 170 GiB local CloudNativePG instance on the Ryzen, the restored RabbitMQ 4.2.9 broker and its replicated 2 GiB claim, AIStor on the i3, external secrets, settings and network policies |
| Dashboard access | Watchtower route, eBay notification route and separate Authentik proxies for the two consoles |

The [release updater](../../infrastructure/updates/watchtower.md) proposes one chart digest. The chart pins the application and eBay compliance images from the same commit. Leave `images.application.ref` and `images.compliance.ref` unset so both compliance roles and the application use the verified publication. Review database migrations before merging. Argo CD sync stays manual.

Keep the Docker stack stopped and preserve independent copies of both archives. Run one core publisher, one scheduler and one each of the Chrono24, eBay and image workers. The scheduler can queue overdue saved searches on its first pass and also runs lead, price and Adverts dispatch. The Adverts worker and Decider stay off. Leave the Adverts backlog and dead letters alone.

The [native PostgreSQL runbook](postgres-native.md) covers the transition to a single 170 GiB NVMe volume on `aether-01`. Watchtower and its [nightly dump](../../infrastructure/backups/README.md) both use `watchtower-postgres-rw`. The dump runs on the i3 and stays on its HDD.

## Aether vault

The [repository credential](../../clusters/aether/watchtower-repository.yaml) supplies Argo CD with read access to the exact OCI chart repository. The application pods use the existing image pull Secret in `watchtower`. Both credentials use the same `ghcr-pull` vault item. Its account needs read access to the chart, Watchtower image and eBay compliance image. Limit access to ExternalSecrets in these namespaces.

| Item | Fields | Purpose |
| --- | --- | --- |
| `ghcr-pull` | `username`, `password` | Read the Watchtower application image, compliance image and chart |
| `watchtower-postgres` | `password` | Dedicated database owner |
| `watchtower-rabbitmq` | `username`, `password` | Management access for the web app and `worker-core`, plus worker AMQP access |
| `watchtower-s3` | `accessKey`, `secretKey` | Scoped media account for the web app and image worker |
| `watchtower-ebay` | `clientId`, `clientSecret` | Production App ID and Cert ID for web, scheduler and eBay worker |
| `watchtower-ebay-webhook` | `endpoint`, `verificationToken` | Exact public callback URL and matching eBay verification token |
| `watchtower-minio` | `username`, `password`, `license` | AIStor administrator and license |
| `rabbitmq-oidc` and `minio-oidc` | `username`, `password`, `cookieSecret` | Separate Authentik clients and cookie keys |
| `aether-watch-oidc` | `password` | Existing Authentik client secret |

## Console access

[Follow the HDD preparation and bucket instructions](minio-setup.md) before the first full sync. Stage both OIDC client secrets before merging the dashboard changes. Give the owner direct membership in each console group and verify that a nonmember is denied. Use the existing RabbitMQ login or the new AIStor administrator after signing in through Authentik.

- [RabbitMQ](https://rabbitmq.lucurlings.nl) requires `RabbitMQ Admins`. Allow only the RabbitMQ proxy to reach management from the Authentik namespace. Within Watchtower, only the web app and `worker-core` can reach the management API on TCP 15672. The core worker checks that each queue has drained before automatically cancelling stale jobs for that queue. AMQP on port 5672 is private to the four worker roles and the two eBay compliance workloads.
- [MinIO](https://minio.lucurlings.nl) requires `MinIO Admins`. The proxy uses port 9001. Watchtower uses the private S3 Service on port 9000.

## eBay account deletion

The [compliance image](../../clusters/aether/watchtower.yaml) has its own publication workflow. Its commit can precede the chart when no compliance inputs changed. The dashboard-access chart owns the exact GET and POST route for `https://watch.lucurlings.nl/api/v1/marketplace/ebay/account-deletion`. It targets only the compliance API. The API answers challenges and verifies notification signatures before publishing to RabbitMQ. Of the two compliance workloads, only the worker can reach the database. Keep other Watchtower requests behind Authentik.

## Start scheduled collection

1. After [database verification](postgres-native.md) and [broker inspection](rabbitmq-recovery.md), compare jobs, pending outbox messages and broker queues. Confirm the four source queues are empty with no active marketplace jobs. Keep the recovered claims and broker hostname. Check the production keyset and account-deletion notification settings.
2. Keep the pinned release and schema unchanged for this rollout. Selectively sync both eBay ExternalSecrets and network policies first. Wait for both secrets to be Ready. Start the compliance Service, worker and API, then confirm the eBay challenge, a test notification and the Authentik redirect for the web app. Check the private media bucket. The four workers and scheduler request 2240 MiB and 500m CPU on aether-01. Allow another 2 GiB and 100m CPU on the node selected for FlareSolverr. Keep one browser replica because Chrono24 reuses sessions across requests.
3. Selectively sync the internal browser Service and Deployment, then the web Deployment and workers. Check the rollouts and worker logs. The web pod restarts to load its eBay settings. Core can publish the pending price refresh and requeue unfinished deliveries. The image worker can fetch previously failed URLs encountered in new searches.
4. In Operations → Queues and workers, resume marketplace images if paused, then Chrono24 and eBay detail and discovery. Start the scheduler by selectively syncing its Deployment. Check scheduler health, consumer counts, outbox publishing and recent runs. To stop new scheduled work, stop the scheduler and pause the affected queues. Neither action cancels existing jobs.

These selective syncs skip the migration hook. For future releases compare the migration history first, review the full diff and run a full manual sync with pruning off when migrations are required. Inspect a failed migration before retrying.

## Later steps and recovery

The new bucket started empty. Keep the original object keys and image backup. Avoid repair, cleanup and bulk downloads until the older images are recovered.

If a hook fails, inspect the Job and database state. For a web-only regression with unchanged schema, revert the release change in Git and manually sync the reviewed revision. Stop writers and plan recovery before any schema rollback. Never rerun a restore against a nonempty target.
