# Bugsink

Start fresh. Leave the old database and event history out of the migration. The deployment starts at zero while CloudNativePG creates the database and External Secrets synchronizes credentials.

## Prepare

- Merge the shared PostgreSQL prerequisites. Verify the `bugsink` role owns its new database and cannot connect to other app databases.
- In the Aether vault, use the same 40+ character random alphanumeric `bugsink-postgres/password` as the managed role. Generate a separate long random `bugsink/secretKey` of at least 64 characters. Set `bugsink/createSuperuser` to `email:password` for the first login. See [Bugsink settings](https://www.bugsink.com/docs/settings/).
- Verify both resources before starting the app.

```sh
kubectl -n postgresql get databases.postgresql.cnpg.io aether-postgres-bugsink -o yaml
kubectl -n bugsink wait --for=condition=Ready externalsecret/bugsink-config --timeout=2m
```

## Launch

1. Set the deployment to one replica in Git. The image runs migrations and starts the web process and background worker. Check `/health/ready` on `bugsink:8000` with the host header `bugsink.lucurlings.nl`.
2. Log in privately and rotate the bootstrap password. Remove both the `CREATE_SUPERUSER` template key and its `createSuperuser` mapping from `credentials.yaml`. Reconcile, restart the pod and remove the bootstrap field from the vault.
3. Create fresh projects and update clients to their new DSNs. Before enabling public traffic, restrict dashboard access, verify proxy headers and send a test exception from an SDK without a browser session. Confirm it appears in the intended project.

The shared PostgreSQL cluster has 10 GiB per instance. The proposed limit of 10,000 retained events per project does not limit stored bytes. Check effective settings, payload sizes and free space after enabling ingestion. The image keeps its temporary worker queue inside the pod. Drain ingestion before a planned restart. For rollback, stop new traffic and return the deployment to zero without deleting the database.

## Release controls

The parent app tracks `main`. This child requires a manual sync and reads only top-level YAML. Review the diff before syncing, including resources that can be created while replicas are zero. Sync again after each intentional change in Git. Leave automatic pruning off during recovery.

Review the shared application prerequisites before the first sync. This namespace needs the `onepassword` store. Check the ExternalSecret conditions before starting a workload.

### Optional public access

Proposed hostnames are `bugsink.lucurlings.nl`. Only numeric project envelope and store endpoints are included. Verify the regex with Envoy and check project authentication, payload limits and cross-origin behavior. Keep the dashboard and all other endpoints private.

After private testing, add `gateway.lucurlings.nl/allow: "true"` to the managed namespace labels in the Argo CD Application and move `exposure/route.yaml` beside `service.yaml` in a reviewed change. Sync and check `Accepted` and `ResolvedRefs`. Verify an anonymous client sees only the intended pages. To close public access, remove the route from Git and explicitly prune that HTTPRoute before removing the label.
