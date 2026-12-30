# Infrastructure dashboard access

[values.yaml](values.yaml) defines two sets of Authentik registrations.
Each client has a confidential OIDC provider. Infrastructure dashboards
require the named app's administrator group. Jellyfin permits regular viewers.
The worker reads two blueprints and their credentials from mounted
Kubernetes volumes. External Secrets reads the credentials from the
Aether vault.

| Clients | Blueprint | Where login is handled |
| --- | --- | --- |
| Grafana, Argo CD, Jellyfin and Seerr | `native-oidc` | Each application's existing OIDC integration |
| Longhorn, Hubble, Prometheus, Alertmanager, Sonarr, Radarr, Prowlarr, SABnzbd, Devstation and Watchtower | `dashboard-oidc` | Envoy on each dashboard route |

The [Devstation editor](../../../applications/agent-devstation/README.md)
uses the `code` slug. Membership in `Devstation Admins` grants shell access
to the same persistent workspace. Keep this group limited to its owner.

[Watchtower](../../../applications/watchtower/README.md) exposes the UI and API
under the same `watch` host. Keep `Watchtower Admins` limited to its owner.
The API includes operations that can change the restored database and queues.

## Console proxies

The [Watchtower consoles](../../../applications/watchtower/README.md#console-access) use two independent OAuth2 Proxy clients. RabbitMQ needs browser-supplied HTTP Basic credentials. The AIStor Console needs its own session cookie. The standard dashboard filter removes both, so each console uses its own OIDC proxy and retains its application login.

Each console route targets only its proxy in the Authentik namespace on port 4180. The route-level policy allows traffic to this proxy and enforces CSRF protection. No route or ReferenceGrant points to either raw console. The proxy checks the issuer and exact group, and Authentik checks a separate group binding per client. Sessions expire after 15 minutes. Keep both groups restricted to the owner.

Before merging, create `rabbitmq-oidc` and `minio-oidc` in Aether. Set the usernames to `aether-rabbitmq` and `aether-minio`. Generate independent client passwords and independent URL-safe base64 cookie keys with 32 bytes of entropy. Store each key in a concealed `cookieSecret` field. Stage only the two ExternalSecrets first and wait for Ready before Authentik mounts them. Restart the corresponding proxy when rotating its environment secrets.

## Native OIDC applications

The native blueprint matches providers by the existing client ID,
applications by slug and group bindings by target and order. The
`argocd-oidc` and `grafana-oidc` items supply the same username and
password fields to Authentik and the respective application. Keep these
IDs stable. Changing one can create a second provider. Edit these
registrations through Git because the worker reapplies managed fields.

The launch URL and callback serve different purposes. Argo CD launches
at `/auth/login` and receives the callback at `/auth/callback`. Grafana
launches at its root and receives the callback at `/login/generic_oauth`.
Keep the signing key, subject mode, mappings and existing grants stable
during adoption. Verify both logins in a private window with an admin
session still available for recovery. See the [recovery steps](../../../docs/architecture-decisions.md#007--reverse-proxy-and-authentication).

Jellyfin uses the authorization code grant and the strict callback
`https://jellyfin.lucurlings.nl/sso/OID/redirect/authentik`.
Keep the existing client, issuer and hashed user ID subject mode. The Authentik
worker reads the `jellyfin-oidc` Login in the Aether vault. The
[Jellyfin ExternalSecret](../../../clusters/aether/jellyfin-oidc.yaml) supplies
the client secret for setup. [K0lin's SSO Authentication plugin](../../../applications/jellyfin/#authentik-sign-in)
saves a copy of that secret in its configuration. Update the plugin after a
rotation. Treat configuration backups as sensitive.

All authenticated users can sign in. A second `profile` mapping on the Jellyfin
provider adds `jellyfin.roles` alongside the standard `preferred_username`.
Eligible accounts get `viewer` and the hashed subject used by Live TV.
Direct members of `Jellyfin Full Access` get `extra-libraries`. Direct members
of `Jellyfin Admins` get `jellyfin-admin`. Keep both checks independent.
Leave the library group out of application access policies.

The mapping withholds roles for the reserved local administrator name and
64-character hexadecimal account keys. Never issue or recycle a username
that belongs to another Jellyfin user. After the blueprint applies, migrate
[account links and permissions](../../../applications/jellyfin/#library-access)
in the existing provider. The chart does not edit the Jellyfin database.

The [Seerr preview](../../../applications/seerr/) registers a separate
`seerr-oidc` Login in the Aether vault. Sync it before rolling the Authentik
worker. The launcher opens `https://seerr.lucurlings.nl`. The two strict
HTTPS redirects on that host support login and account linking. All Authentik
users can sign in. The direct route also allows Jellyfin sign-in. Seerr
stores its own permissions and a copy of the client secret. Update both
ends during rotation.

## Envoy OIDC dashboards

Each dashboard requires its own `adminGroup` from [values.yaml](values.yaml).
For example, opening Radarr requires `Radarr Admins`, and membership in
`Sonarr Admins` alone does not grant Radarr access. Argo CD and Grafana also
require their own groups in both Authentik and the application settings.
Reserve `authentik Admins` for managing Authentik. Authentik superusers
can change group memberships, so protect those accounts separately.

Before switching, assign the intended operator directly to each group
and check their profile contains the group names. Keep kubectl available.
Use standalone groups without superuser rights, parents, children or roles.
Blueprints create missing groups but leave membership to the operator.
Each protected app has one group binding at order 0. Match on application
and order to update the existing binding without leaving the old one active.
Reauthenticate and verify access after deployment. Revoke existing sessions
separately where an immediate access change is required.

Envoy
checks the issuer, audience, signature and group on the ID token.
The Gateway denies requests if the route policy is missing. Each
ReferenceGrant names one Service and permits references from HTTPRoutes
in the authentik namespace. Only trusted administrators should manage
routes in that namespace. Internal service traffic and Kubernetes
port-forwarding bypass browser authentication.

## Shared HTTPS listener

The [Gateway](../gateway/gateway.yaml) uses one HTTPS listener for all
hosts on the apex and wildcard certificate. Browsers can [reuse an HTTP/3
connection](https://www.rfc-editor.org/rfc/rfc9114.html#section-3.3) across
these hosts. Separate listeners can send a request to the original host’s
route table and return a 404 before it reaches Authentik.

The [client policy](../gateway/client-traffic-policy.yaml) preserves encoded
slashes and backslashes on **all HTTPS routes**. RabbitMQ needs the encoded
virtual host `%2F` in its [management API](https://www.rabbitmq.com/docs/4.2/management#reverse-proxy).
Keep `proxyRawPath` enabled on the console proxy. Access rules apply to whole
hosts. Before adding path-based access rules, check how the gateway and the
application each interpret encoded separators.

Port 80 still redirects to HTTPS.
Envoy negotiates HTTP/2 or HTTP/1.1 over TCP 443. The
[client policy](../gateway/client-traffic-policy.yaml) adds HTTP/3 over
UDP 443 on the same Service. Forward both protocols to 192.168.1.241.
Keep TCP available for clients and networks without QUIC.

The namespace label `gateway.lucurlings.nl/allow: "true"` permits HTTPS
route attachment. The admission policy reserves dashboard hostnames for
the Authentik namespace. Other namespaces must specify exact hosts on
this listener. Admission only checks new or updated routes. Check for
existing conflicting routes before publishing another dashboard.

The HTTPRoute policy takes precedence over the Gateway policy.
`dashboard-deny` is the fallback on both ports. Only list an HTTPRoute
under `directRoutes` when it deliberately handles its own sign-in, serves
public content or redirects HTTP. A direct policy allows requests through
Envoy without its OIDC check. Never reuse that route name for a protected
service. Remove obsolete direct entries when deleting their routes.

In dashboard-access, waves -4 and -3 install the admission policy and
binding. Wave -2 adds direct exceptions before wave -1 expands the deny
policy. Wave 0 attaches dashboard routes and their OIDC policies. The
gateway app syncs separately. During a listener migration expect possible
brief 404s or 403s until both apps settle. Keep kubectl available for recovery.

## Add an Envoy dashboard

1. Choose a unique slug for the host and a Service port. Check that the
   client works with a browser sign-in redirect. Reserve the Authentik
   application slug and client ID `aether-<slug>`.
2. Create a Login in the Aether vault titled `aether-<slug>-oidc` with
   that client ID as username and a generated password. Add its Secret
   name to `blueprints.secrets` in [the Authentik application](../../../clusters/aether/authentik.yaml).
3. Add the dashboard to `dashboards` in [values.yaml](values.yaml).
   The chart generates its exact hostname, HTTPRoute, policy and grant.
   Keep service references limited to the UI port. Reuse the HTTPS listener.
4. Render with `helm template dashboard-access . -n authentik`. Check
   that anonymous access redirects to Authentik, a regular user is
   denied and an administrator reaches the intended dashboard. Check
   API paths as well as the home page.

## Session defaults

Authentik applies `sessionDays` to new browser logins through the User
Login stages listed in `loginStages`. Reuse an existing stage in new flows
or add the stage name to the list. Missing stages are skipped. The
remember-me option adds no extra time. Network bindings and MFA stay
unchanged. A seven-day session can persist after the browser is closed.

Envoy dashboards, Grafana and Argo CD request `offline_access` and renew
short-lived tokens as needed. Authentik rotates the refresh token on
use, renewing its seven-day validity. A refresh token may outlive the
Authentik browser session. When revoking access, revoke the application's
refresh tokens too. Argo CD and Grafana also cap their own sessions at
seven days from login. Keep the limits in [Argo CD](../../../clusters/aether/argocd.yaml)
and [Grafana](../../../clusters/aether/grafana.yaml) aligned with this default.

Jellyfin uses the same Authentik browser session at sign-in. Its plugin
creates a separate Jellyfin session and needs no offline access.
Use Jellyfin Web to verify this flow. The native iPhone client has a
[reported crash with a custom SSO button](https://github.com/jellyfin/jellyfin-ios/issues/783).

After both blueprints apply, use a fresh browser session to sign in.
Check an authenticated action in Argo CD and Grafana after six minutes
and in SABnzbd after 16 minutes. Verify that a signed-out visitor must
authenticate and a regular user is denied access to admin dashboards.

## Operations

After rotating a password, wait for the ExternalSecrets in Authentik
and the native app's namespace, if applicable, to sync. Wait for the
worker's mounted file to update. To reapply the blueprint,
run `kubectl -n authentik exec deploy/authentik-worker -- ak apply_blueprint mounted/cm-dashboard-oidc/dashboards.yaml`.
For the native applications use
`mounted/cm-native-oidc/native.yaml` instead. To validate a blueprint
without persisting its changes, add `--dry-run` after `apply_blueprint`.
Treat validation logs as confidential.

After rotating Grafana's client secret, run
`kubectl -n grafana rollout restart deployment/grafana` so Grafana
reloads its environment. Verify a new login in a private window.

To take a dashboard offline, remove its HTTPRoute and ReferenceGrant
in Git first. Verify access is closed before removing its policy,
group binding or client. Removing a blueprint entry does
not by itself remove an existing Authentik application.
