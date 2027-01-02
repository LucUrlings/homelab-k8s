# Umami and Bugsink on Aether

## Stage privately

The shared PostgreSQL and 1Password apps reconcile on merge. The two child
applications need manual sync. The first change keeps both Deployments at zero
with no routes. Before merging, check both shared PostgreSQL instances,
streaming replication, free space and a restorable backup. The two 10 GiB
volumes contain copies of the same data. The Watchtower dump excludes this
cluster. Check for existing roles, databases, namespaces and hostnames.
Limit permission to edit ExternalSecrets in these namespaces to trusted admins.

In the Aether vault, create the following items if absent. Do not overwrite
existing credentials. Use independent 48-character alphanumeric database
passwords to keep connection URLs safe.

| Item | Fields |
| --- | --- |
| umami-postgres | username umami and password |
| bugsink-postgres | username bugsink and password |
| umami | appSecret, original value for a migration |
| bugsink | secretKey, random 64 characters |

After merging, confirm the two role secrets are Ready and both logins have
reconciled. Each role should have login enabled and no administrative privileges.
Check Authentik and Aveon. Sync both new apps manually in Argo CD without
pruning. Check the Database objects, app secrets and deployment counts.

```sh
k() { kubectl --context admin@aether "$@"; }
k -n postgresql wait --for=condition=Ready externalsecret/umami-postgres externalsecret/bugsink-postgres --timeout=3m
k -n postgresql get cluster.postgresql.cnpg.io aether-postgres -o json | jq '.status | {readyInstances,managedRolesStatus}'
for app in umami bugsink; do
  k -n postgresql wait --for=jsonpath='{.status.applied}'=true databases.postgresql.cnpg.io/aether-postgres-"$app" --timeout=3m
  k -n "$app" wait --for=condition=Ready externalsecret/"$app"-config --timeout=3m
  k -n "$app" get deployment,httproute
done
```

Verify database ownership and isolation and follow the [Umami restore](umami/README.md)
before startup. Use a fresh Bugsink database unless a separate migration is planned.

## Launch

The launch change enables single replicas and creates two OAuth2 Proxy consoles.
Before merging, stage the two new ExternalSecrets from the rendered dashboard
chart and wait for both to be Ready. The Authentik worker mounts these Secrets
and automatically rolls out when the change merges. Create these Login items in
Aether first. Each needs its own strong random password and concealed cookieSecret
containing URL-safe Base64 of 32 independent random bytes.

| Item | Username | Allowed group |
| --- | --- | --- |
| umami-oidc | aether-umami | Umami Admins |
| bugsink-oidc | aether-bugsink | Bugsink Admins |

Each app mounts a ConfigMap named aether-postgres-ca containing only the
shared cluster's public ca.crt. Populate it in each app namespace before startup
and refresh it on CA rotation. Verify the service identity aether-postgres-rw.postgresql.svc.
Never copy the CA private key. Restart each app after updating trust or credentials.

After merging, verify the Authentik worker, providers and both proxies.
Grant group membership only to intended admins. Check the dashboard DNS
records for umami.lucurlings.nl and bugsink.lucurlings.nl separately.
Sync the app Deployments without pruning. Leave collection routes deselected
until private tests pass. Verify the redirect for anonymous visitors, denial
for unrelated accounts, and application login for authorized users.
Follow [Bugsink setup](bugsink/README.md) to create the first user.

## Optional public collection

If enabled, the only public routes use separate hosts and dedicated direct
policies. Check DNS and TLS before cutover. Sync only the reviewed collection
routes and check Accepted and ResolvedRefs on the HTTPS listener. Test real
cross-origin preflight, site events and SDK delivery. A GET on the root,
login pages and management APIs of either collection host must fail.
Check existing host usage before changing any DNS records.

To withdraw collection, remove the routes from Git and explicitly prune just
those HTTPRoutes before removing their direct policies. Drain ingestion before
maintenance. To pause the apps, return the Deployments to zero and sync. Keep the
databases, roles, credentials and recovery copies. A schema migration may require
a database restore to roll back. Set up ongoing backups for the shared cluster
before relying on these services.
