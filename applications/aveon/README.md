# Aveon

Start with fresh PostgreSQL, Redis and ASP.NET Data Protection keys. Previous accounts, cookies and cached searches will not carry over. Both deployments start at zero. Syncing the draft can still provision the database, Secrets and two 1 GiB Longhorn claims.

## Prepare

Merge the shared PostgreSQL prerequisites and check that the `aveon` role can access only its own application database. Populate these fields in the Aether vault.

| Item and field | Value |
| --- | --- |
| `aveon-postgres/password` | Same 40+ character random alphanumeric password used for the managed role |
| `aveon/redisPassword` | Separate 40+ character random alphanumeric password for the Redis config and client |
| `aveon/flightApiKey` | Flight API credential |

```sh
kubectl -n postgresql get databases.postgresql.cnpg.io aether-postgres-aveon -o yaml
kubectl -n aveon get pvc
```

## Launch

1. Confirm both claims are bound. Set the Redis deployment in `redis.yaml` to one replica in Git. Wait for the authenticated readiness probe. The ingress policy permits only Aveon pods in this namespace. Redis retains its append-only log across restarts.
2. Review the Compose defaults for search budgets and airport catalog refresh. Check the initial provider costs before allowing traffic. Set the application in `deployment.yaml` to one replica in Git. Its startup initializes the database schema and roles.
3. The init container copies the bundled web assets into writable temporary storage so the non-root entrypoint can render the site for `https://aveon.lucurlings.nl`. Verify `/` and `/sitemap.xml` on `aveon:8080`. Confirm the public URL, initial administrator access, a small search and Redis caching before opening the route.
4. Verify a login cookie survives a pod restart and the application writes keys to the mounted Data Protection directory. Restrict access to that volume. To roll back, close the route and set Aveon to zero before stopping Redis. Preserve the claims and database.

When rotating the Redis password, stop Aveon, wait for both Secrets to refresh, restart Redis and then restart the app. A running Redis server reads the password at startup.

## Release controls

The parent app tracks `main`. This child requires a manual sync and reads only top-level YAML. Review the diff before syncing, including resources that can be created while replicas are zero. Sync again after each intentional change in Git. Leave automatic pruning off during recovery.

Review the shared application prerequisites before the first sync. This namespace needs the `onepassword` store. Check the ExternalSecret conditions before starting a workload.

### Optional public access

Proposed hostnames are `aveon.lucurlings.nl`. Test public pages and application authentication, disable unintended registration and check API usage limits.

After private testing, add `gateway.lucurlings.nl/allow: "true"` to the managed namespace labels in the Argo CD Application and move `exposure/route.yaml` beside `service.yaml` in a reviewed change. Sync and check `Accepted` and `ResolvedRefs`. Verify an anonymous client sees only the intended pages. To close public access, remove the route from Git and explicitly prune that HTTPRoute before removing the label.
