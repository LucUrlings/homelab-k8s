# Umami

Restore the three existing websites and their analytics before starting the application. Keep `replicas: 0` until the restore is verified. Syncing these manifests can already create the database and Secrets.

## Before the restore

1. Merge the shared PostgreSQL prerequisites first. Confirm the `umami` role can connect only to its own application database. Check free space on the shared 10 GiB cluster.
2. In the Aether vault, set `umami-postgres/password` to the same 40+ character random alphanumeric password used for the managed role. Set `umami/appSecret` to the **original** `UMAMI_APP_SECRET` from the archived environment. Keep the recovered files outside Git.
3. Check that the database is owned by `umami`, `pgcrypto` is installed, and the ExternalSecret is ready. Confirm the container image matches the captured release before allowing automatic migrations.

```sh
kubectl -n postgresql get databases.postgresql.cnpg.io aether-postgres-umami -o yaml
kubectl -n umami wait --for=condition=Ready externalsecret/umami-config --timeout=2m
```

## Restore once

Use a **final** custom-format logical dump made after stopping analytics writes. For a cold Docker volume backup, start an isolated PostgreSQL 15 instance on a writable copy and use `pg_dump -Fc`. Leave the original archive intact. The early rehearsal dump can miss later traffic.

Forward the primary in a separate terminal with `kubectl -n postgresql port-forward svc/aether-postgres-rw 15432:5432`. From a private directory with PostgreSQL 18 tools, inspect the archive and confirm the target has no application tables. The operator owns the extension, so omit its entry and comment from the restore list.

```sh
export PGHOST=127.0.0.1 PGPORT=15432 PGDATABASE=umami PGUSER=umami PGSSLMODE=require
psql -X -c "SELECT extname FROM pg_extension" -c "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
pg_restore -l umami.dump | grep -vE ' (EXTENSION - pgcrypto|COMMENT - EXTENSION pgcrypto)( |$)' > umami.list
```

Run only against the verified empty target. The tools prompt for the application role password.

```sh
pg_restore --single-transaction --no-owner --no-acl --use-list=umami.list --dbname=umami umami.dump
psql -X -c 'SELECT count(*) FROM website'
```

Compare website IDs, event counts and the latest event timestamp with the source. Keep a recoverable dump before the first application start. If verification fails, keep traffic off and investigate the target before retrying.

## Launch

Set the deployment to one replica in Git. Verify `/api/heartbeat` on `umami:3000` and check the dashboard privately. Protect the dashboard and management API. Test tracking on an existing site through `umami.lucurlings.nl`, checking that the script loads and a new event appears without an interactive login. If the rollout fails, return to zero replicas and preserve the database for recovery.

## Release controls

The parent app tracks `main`. This child requires a manual sync and reads only top-level YAML. Review the diff before syncing, including resources that can be created while replicas are zero. Sync again after each intentional change in Git. Leave automatic pruning off during recovery.

Review the shared application prerequisites before the first sync. This namespace needs the `onepassword` store. Check the ExternalSecret conditions before starting a workload.

### Optional public access

Proposed hostnames are `umami.lucurlings.nl`. Only the tracker files and collection endpoint are included. Keep management pages and all other APIs private. Check cross-origin preflight, event collection and the script names against the selected image.

After private testing, add `gateway.lucurlings.nl/allow: "true"` to the managed namespace labels in the Argo CD Application and move `exposure/route.yaml` beside `service.yaml` in a reviewed change. Sync and check `Accepted` and `ResolvedRefs`. Verify an anonymous client sees only the intended pages. To close public access, remove the route from Git and explicitly prune that HTTPRoute before removing the label.
