# Umami on Aether

[Deployment and recovery runbook](../umami-bugsink.md)

The original migration plan covers three existing sites. Keep the final archive,
the original APP_SECRET and any separate two-factor encryption key in secure storage.
Store the original secret in the Aether vault under umami/appSecret. When a separate
TWO_FACTOR_ENCRYPTION_KEY was used, add that field to the ExternalSecret before
launching. Keep all old credentials outside Git. If the original system is still
collecting events, freeze it before making the final export.

## Restore an existing installation

Use a trusted final custom-format dump from pg_dump. For a cold Docker volume,
use a writable copy with the original PostgreSQL major version to take the logical
dump. Keep the original archive intact. Confirm the source version supports a
direct upgrade. The first start [applies migrations](https://docs.umami.is/docs/updates).

Keep the Deployment at zero. From a separate terminal, forward the writable service.

```sh
kubectl --context admin@aether -n postgresql port-forward svc/aether-postgres-rw 15432:5432
```

With PostgreSQL 18 tools in a private directory containing umami.dump,
use the application role over the tunnel. Check for an empty database, the
expected owner and pgcrypto. The checks must pass before continuing.

```sh
umask 077
export PGHOST=127.0.0.1 PGPORT=15432 PGDATABASE=umami PGUSER=umami PGSSLMODE=require
psql -X -v ON_ERROR_STOP=1 -c "SELECT current_database(), current_user, pg_get_userbyid(datdba) AS owner FROM pg_database WHERE datname=current_database()" -c "SELECT extname FROM pg_extension" -c "SELECT tablename FROM pg_tables WHERE schemaname='public'"
pg_restore -l umami.dump > umami.full.list
grep -vE ' (EXTENSION - pgcrypto|COMMENT - EXTENSION pgcrypto)( |$)' umami.full.list > umami.list
```

Inspect the list. The operator manages pgcrypto. Run this only once, on the verified
empty target. If a failure occurs, investigate before retrying.

```sh
pg_restore --single-transaction --no-owner --no-acl --use-list=umami.list --dbname=umami umami.dump
psql -X -v ON_ERROR_STOP=1 -c "SELECT website_id FROM website ORDER BY website_id" -c "SELECT website_id,count(*),max(created_at) FROM website_event GROUP BY website_id ORDER BY website_id" -c "SELECT migration_name,finished_at FROM _prisma_migrations ORDER BY started_at DESC LIMIT 5"
```

Compare with the frozen source, including sites with zero events. Keep the database
offline on any mismatch. Stop the port forward after verification. For a deliberate
fresh install, skip the restore and use an independent random app secret.
After first sign-in replace any default password immediately.

When public tracking is enabled, use https://stats.lucurlings.nl/script.js
with the correct website ID. Check that the actual page sends an event to
https://stats.lucurlings.nl/api/send and verify it appears on the right site.
Session replay is outside this setup. Check real login and collection in
addition to the static heartbeat.
