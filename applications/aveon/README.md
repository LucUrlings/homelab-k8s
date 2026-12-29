# Aveon

Aveon serves the website and API in one pod. Redis runs in its own pod. Kubernetes can place them together or on different nodes. Each has one replica, so a restart can interrupt service. Longhorn stores the ASP.NET Data Protection keys and Redis data on separate 1 GiB claims. Neither pod needs access to the media HDD.

The existing CloudNativePG cluster hosts a fresh `aveon` database. The application connects to the writable service over TLS. The web and API processes share the same application image. Its login is restricted to that database. No accounts, cookies or cached searches are imported.

## Before a fresh install

The `onepassword` and `postgresql` Argo CD applications sync automatically. They allow the Aveon namespace to use the Aether secret store and configure a login and two authentication rules on the shared PostgreSQL cluster. Restrict permission to create ExternalSecrets in the namespace to trusted administrators.

Check that both instances are ready and replication is streaming. Check the available disk space and confirm you have a recent backup of Authentik. Both existence checks should return false. Stop and review any existing database or role before proceeding.

```sh
kubectl cnpg status aether-postgres -n postgresql
PRIMARY=$(kubectl -n postgresql get clusters.postgresql.cnpg.io aether-postgres -o jsonpath='{.status.currentPrimary}')
kubectl -n postgresql exec "$PRIMARY" -c postgres -- df -h /var/lib/postgresql/data
kubectl -n postgresql exec "$PRIMARY" -c postgres -- psql -X -d postgres -c "
  SELECT EXISTS (SELECT FROM pg_database WHERE datname='aveon') AS db_exists,
         EXISTS (SELECT FROM pg_roles WHERE rolname='aveon') AS role_exists;"
```

Check the **Aether** vault for these items first. Create any that are missing. Use a Login named `aveon-postgres` with username `aveon` and a Secure Note named `aveon`. Use two different, randomly generated 48-character passwords containing letters and digits only. Keep the two custom fields at the top level and match the spelling exactly.

| Item | Field | Value |
| --- | --- | --- |
| `aveon-postgres` | `password` | PostgreSQL password for `aveon` |
| `aveon` | `redisPassword` | Redis password, concealed |
| `aveon` | `flightApiKey` | New FlightAPI key, concealed |

## Start privately

Aveon syncs manually. For a fresh install, keep **HTTPRoute/aveon** deselected through both private syncs. If that route already exists, deselecting it leaves it online. Withdraw it first if you need private testing.

1. Check that PostgreSQL has reconciled the `aveon` role, both instances are ready and Authentik sign-in still works.

   ```sh
   kubectl -n argocd wait --for=create application/aveon --timeout=5m
   kubectl -n argocd get applications onepassword postgresql aveon
   kubectl -n postgresql wait --for=create externalsecret/aveon-postgres --timeout=5m
   kubectl -n postgresql wait --for=condition=Ready externalsecret/aveon-postgres --timeout=3m
   kubectl -n postgresql get clusters.postgresql.cnpg.io aether-postgres -o json | jq '.status | {readyInstances, managedRolesStatus}'
   PRIMARY=$(kubectl -n postgresql get clusters.postgresql.cnpg.io aether-postgres -o jsonpath='{.status.currentPrimary}')
   kubectl -n postgresql exec "$PRIMARY" -c postgres -- psql -X -d postgres -c "
     SELECT rolname, rolcanlogin, rolsuper, rolcreatedb, rolcreaterole, rolreplication
     FROM pg_roles WHERE rolname='aveon';"
   ```

   Expect one `aveon` row with only `rolcanlogin` true. If the role is still pending, let the operator reconcile it before starting the database.

2. In Argo CD, select **aveon → Sync** and deselect **Deployment/aveon** and **HTTPRoute/aveon**. Keep **Deployment/aveon-redis** selected. Sync without pruning. Check that the database is applied, both claims are bound, Redis is ready and there is no public route.

   ```sh
   kubectl -n postgresql wait --for=jsonpath='{.status.applied}'=true databases.postgresql.cnpg.io/aether-postgres-aveon --timeout=3m
   kubectl -n aveon wait --for=condition=Ready externalsecret/aveon-config externalsecret/aveon-redis --timeout=3m
   kubectl -n aveon rollout status deployment/aveon-redis --timeout=3m
   kubectl -n aveon wait --for=jsonpath='{.status.phase}'=Bound pvc/aveon-keys pvc/aveon-redis --timeout=3m
   kubectl -n aveon get pvc,httproute
   ```

3. Sync again without pruning, excluding only **HTTPRoute/aveon**. Aveon applies its schema migrations and creates the application roles on startup. The first registered account gets the ordinary User role. Aveon uses its own credentials and does not inherit any Authentik group permissions.

   ```sh
   kubectl -n aveon rollout status deployment/aveon --timeout=5m
   kubectl -n aveon get pods -o wide
   kubectl -n aveon port-forward --address 127.0.0.1 svc/aveon 18080:8080
   ```

4. In a second terminal, check the website, anonymous API response and cookie flags without loading the frontend. A cookie-free logout request should expire the ASP.NET Identity application cookie. Simulate the proxy's HTTPS header and print only the check result.

   ```sh
   curl -qfsS -o /dev/null -w 'Website %{http_code}\n' http://127.0.0.1:18080/
   curl -qfsS http://127.0.0.1:18080/sitemap.xml | grep -F '<loc>https://aveon.lucurlings.nl/</loc>'
   curl -qfsS http://127.0.0.1:18080/api/v1/auth/me | jq -e '.isAuthenticated == false'
   curl -qfsS -X POST -D - -o /dev/null -H 'X-Forwarded-Proto: https' http://127.0.0.1:18080/api/v1/auth/logout |
     awk 'tolower($0) ~ /^set-cookie: \.aspnetcore\.identity\.application=/ && tolower($0) ~ /; *secure(;|[[:space:]]|$)/ {ok=1} END {print ok ? "Secure cookie detected" : "Check failed"; exit !ok}'
   ```

5. Opening the website in a browser can consume FlightAPI credits even before a manual search. Review provider limits first. Then test registration, login, a small search and Redis caching on [localhost](http://127.0.0.1:18080/). Check that the login survives a restart. Reconnect the port forward if the pod changes.

## Public access after testing

[Aveon](https://aveon.lucurlings.nl) handles login and open registration. The `direct-aveon` policy applies only to its HTTPS route. Anonymous requests can consume FlightAPI credits. The per-search limits and Redis cache do not set a daily spending cap.

Wait for the parent application to apply the Aveon namespace label configuration and for `dashboard-access` to create `direct-aveon`. Sync Aveon without pruning, including **HTTPRoute/aveon**. Check for the namespace label, `Accepted=True` and `ResolvedRefs=True` on the HTTPS listener, and an anonymous API response.

```sh
kubectl get namespace aveon -L gateway.lucurlings.nl/allow
kubectl -n aveon get httproute aveon -o json | jq '.status.parents[] | {parentRef,conditions}'
kubectl -n aveon get securitypolicy.gateway.envoyproxy.io direct-aveon -o yaml
curl -qfsS -o /dev/null -w 'Website %{http_code}\n' https://aveon.lucurlings.nl/
curl -qfsS https://aveon.lucurlings.nl/api/v1/auth/me | jq -e '.isAuthenticated == false'
```

The pinned app uses `SameAsRequest` for cookies. Envoy terminates TLS and supplies `X-Forwarded-Proto`. The [ASP.NET forwarding option](https://learn.microsoft.com/en-us/aspnet/core/host-and-deploy/proxy-load-balancer?view=aspnetcore-10.0#forward-the-scheme-for-linux-and-non-iis-reverse-proxies) accepts forwarded headers without restricting senders. Keep the web service internal and enforce its NetworkPolicy allowing traffic only from the Envoy proxy pods. Repeat the cookie check through the public HTTPS address without supplying a forwarded header. Verify the actual sign-in cookie has `Secure` and `HttpOnly` in browser developer tools.

## Maintenance

Stop Aveon before rotating passwords. Wait for the corresponding secrets in each namespace to refresh. Restart Redis if its password changed, then start Aveon again. To withdraw public access, remove the route before its direct access policy. Preserve the claims, database and credentials during rollback.
