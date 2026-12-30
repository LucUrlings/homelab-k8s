# Watchtower on Aether

[Watchtower](https://watch.lucurlings.nl) uses the existing Envoy and Authentik route for `Watchtower Admins`. The [manual Argo CD Application](../../clusters/aether/watchtower.yaml) combines the upstream Helm chart with a Git directory of Aether resources. Use the same Application and release name so the web Service, Deployment and network policy selectors keep their identities.

| Owner | Resources |
| --- | --- |
| [Watchtower chart 0.0.0-main.242.1](https://github.com/Sublevate/Watchtower/commit/b35e8e5ab8fc32a303c4a156f0771e4449735475) | One web pod and a migration hook on the Ryzen, plus the internal web Service on port 8080 |
| Aether | One 170 GiB local CloudNativePG instance on the Ryzen, the restored RabbitMQ 4.2.9 broker and its replicated 2 GiB claim, AIStor on the i3, external secrets, settings and network policies |
| Dashboard access | Watchtower route and separate Authentik proxies for the two consoles |

The chart digest selects the package built by [the upstream publication](https://github.com/Sublevate/Watchtower/actions/runs/52784254564). Both workloads inherit its embedded application image digest. For an update, verify the chart and image came from the same successful run, compare migrations, and change the chart digest and release reference together.

Keep the Docker stack stopped and preserve independent copies of both archives. All five worker roles, the scheduler, compliance, Decider and FlareSolverr are disabled. The web app uses RabbitMQ management on 15672. AMQP ingress remains blocked. Reconcile restored database work and queue deliveries before enabling processing. Preserve dead letters.

## Aether vault

The [repository credential](../../clusters/aether/watchtower-repository.yaml) supplies Argo CD with read access to the exact OCI chart repository. The web and migrator pods use the existing image pull Secret in `watchtower`. Both credentials use the same `ghcr-pull` vault item. Its account must be able to read both packages. Limit access to ExternalSecrets in these namespaces.

| Item | Fields | Purpose |
| --- | --- | --- |
| `ghcr-pull` | `username`, `password` | Read the Watchtower application image and chart |
| `watchtower-postgres` | `password` | Dedicated database owner |
| `watchtower-rabbitmq` | `username`, `password` | Management access to the restored broker |
| `watchtower-s3` | `accessKey`, `secretKey` | Web configuration for the scoped media account |
| `watchtower-minio` | `username`, `password`, `license` | AIStor administrator and license |
| `rabbitmq-oidc` and `minio-oidc` | `username`, `password`, `cookieSecret` | Separate Authentik clients and cookie keys |
| `aether-watch-oidc` | `password` | Existing Authentik client secret |

## Console access

[Follow the HDD preparation and bucket instructions](minio-setup.md) before the first full sync. Stage both OIDC client secrets before merging the dashboard changes. Give the owner direct membership in each console group and verify that a nonmember is denied. Use the existing RabbitMQ login or the new AIStor administrator after signing in through Authentik.

- [RabbitMQ](https://rabbitmq.lucurlings.nl) requires `RabbitMQ Admins`. Allow only the RabbitMQ proxy to reach management from the Authentik namespace. Leave AMQP blocked.
- [MinIO](https://minio.lucurlings.nl) requires `MinIO Admins`. The proxy uses port 9001. Watchtower uses the private S3 Service on port 9000.

The first rollout uses a selective sync for the new storage resources and network policies before the MinIO Deployment. This avoids restarting Watchtower or running the migration hook. Keep all queue processing off while comparing the restored jobs and deliveries.

## Roll out the web release

1. Confirm the [database restore](postgres-recovery.md) committed and the [broker inspection](rabbitmq-recovery.md) finished. Keep the recovered claims and broker hostname. Check the current recovery point and compare the database migration history with the release. Both inventories have 82 IDs through `20261210211500_ExcludeTypeBListings` for this cutover.
2. Wait for the root app to refresh the child and for `argocd/watchtower-repository` to be Ready. Check that the private chart renders and that Argo CD reports no comparison errors. If GHCR denies access, check the chart package permissions for the existing pull account.
3. Before sync, confirm the PostgreSQL cluster is Ready, the five Watchtower ExternalSecrets are Ready, the access policies are in place and there is no previous migration Job. The hook needs existing credentials, network access and a writable database. On an empty cluster first provision and restore the data services separately.
4. Review the diff, including the migration hook. Expect no new database, storage, broker identity, public route or consumers. Keep pruning off. Run a full manual sync of `watchtower`. [Selective sync skips hooks](https://argo-cd.readthedocs.io/en/stable/user-guide/sync-waves/#how-phases-work). The migrator runs before the web Deployment is replaced. Allow for a brief interruption. Review a failed Job before retrying.
5. Check the successful migration in Argo CD, web rollout and broker queues. Compare ready counts against the inventory and confirm zero consumers and unacknowledged deliveries. Anonymous requests for both `/` and `/api/v1/operations/broker` should redirect to Authentik. Verify the owner can view saved searches and broker statistics, and a regular user is denied. Avoid actions that change jobs or images.

## Later steps and recovery

The new bucket starts empty. Keep the original object keys and image backup. Avoid repair, cleanup and bulk downloads until the older images are recovered.

If a hook fails, inspect the Job and database state. For a web-only regression with unchanged schema, revert the release change in Git and manually sync the reviewed revision. Stop writers and plan recovery before any schema rollback. Never rerun a restore against a nonempty target.
