# Seerr

Run one writer on either node. The 2 GiB Longhorn claim at `/app/config`
stores SQLite, settings, sessions and integration credentials. Media stays
on the NUC. Seerr reaches the media apps over their internal APIs without
mounting the HDD.

[Seerr](https://seerr.lucurlings.nl) handles Jellyfin and Authentik sign-in.
Envoy terminates TLS and forwards requests to port 5055. The `direct-seerr`
policy preserves the application's cookies and both login methods. The
network policy allows TCP 5055 from the Envoy proxy pods and the Jellyfin
pods in the `jellyfin` namespace.

After syncing the Seerr network policy, set **Seerr URL** in SeerrFin to
`http://seerr.seerr.svc.cluster.local:5055` and **External Seerr URL** to
`https://seerr.lucurlings.nl`. Save and reopen the plugin settings to load
the Radarr and Sonarr server lists. Keep Seerr's own Application URL on HTTPS.

The pinned [OIDC preview](https://github.com/seerr-team/seerr/tree/0aa680565233bcfd67bfa4bce5b12f9f89f134da)
has its own database migrations. Back up the configuration and database
before an update.

## Private setup

Argo CD syncs Seerr manually. Keep the existing claim and owner when
publishing. Before starting with an empty database, remove any existing
Seerr HTTPRoute and exclude it from the sync until the owner completes
setup. This keeps the setup wizard private.

The Authentik hostname resolves to Envoy's ClusterIP inside the pod.
Before syncing, verify that the IP serves HTTPS on TCP 443. If the Service
has moved, update the host alias and egress rule together.

```bash
kubectl -n envoy-gateway-system get svc -o json | jq -e '
  [.items[] | select(.metadata.name | startswith("envoy-networking-envoy-")) |
    select(.spec.clusterIP == "10.104.0.155" and
      any(.spec.ports[]; .port == 443 and .protocol == "TCP"))] | length == 1'
```

1. Review the network policy changes in Jellyfin, Radarr and Sonarr. Sync
   those applications without pruning, one at a time. Avoid unrelated diffs.
2. Sync Seerr without pruning, excluding the HTTPRoute during setup.
   Wait for the claim and Deployment.
3. Use a loopback port forward for setup. Choose Jellyfin and sign in with
   the local password for `LucUrlings`. The first user becomes Seerr's owner.
   Keep this as the only administrator. Quick Connect is unavailable until
   initial setup completes.

```bash
kubectl -n seerr get pvc,pods,svc
kubectl -n seerr rollout status deployment/seerr --timeout=5m
kubectl -n seerr port-forward --address 127.0.0.1 svc/seerr 15055:5055
```

Open [the private setup page](http://127.0.0.1:15055). Use HTTP with the
following internal hostnames and ports. Leave the URL base blank.

| Server | Hostname | Port |
| --- | --- | --- |
| Jellyfin | `jellyfin.jellyfin.svc.cluster.local` | 8096 |
| Radarr | `radarr.radarr.svc.cluster.local` | 7878 |
| Sonarr | `sonarr.sonarr.svc.cluster.local` | 8989 |

Use `https://jellyfin.lucurlings.nl` for browser links. Select Movies and
Shows for scanning. Add the Arr API keys privately, test each service and
choose the existing profiles and root folders.

## Identity and release

Reuse the `seerr-oidc` Login in the Aether vault, the `authentik` provider
and issuer `https://auth.lucurlings.nl/application/o/seerr/`. The scopes are
`openid profile email`. Keep existing links. For a new installation, link
the signed-in Jellyfin owner from **Linked Accounts** on the HTTPS site
before enabling new OIDC users. A first OIDC login can create a separate account.

1. In **Settings → General**, set **Application URL** to
   `https://seerr.lucurlings.nl`. In **Settings → Network**, turn on
   **Enable Proxy Support**. Save each page and restart the Deployment.
2. Confirm the owner and both login methods are configured. Wait for the
   parent application to apply the updated Seerr Application, then sync
   Seerr without pruning. Verify the namespace has
   `gateway.lucurlings.nl/allow=true` and the HTTPS route reports
   `Accepted=True` and `ResolvedRefs=True`.
3. Check that the dashboard-access chart has installed `direct-seerr` and
   Authentik has applied both strict HTTPS callbacks, `/login` and
   `/profile/settings/linked-accounts`. The loopback URL is for maintenance
   with Jellyfin credentials. OIDC sign-in requires the public origin.
4. Verify the public login page and confirm that an anonymous request to
   `/api/v1/auth/me` is refused. Test the linked owner, a regular Authentik
   user and an existing Jellyfin login in separate browser sessions.

New users receive **Request** and **Auto-Approve**. A request can trigger
a download immediately. Check that only the owner has administrator rights.
Seerr manages permissions locally, independently of `Seerr Admins`.

## Recovery

To take the public site offline, delete only the `seerr` HTTPRoute in the
`seerr` namespace. Jellyfin can still reach Seerr internally. Manual sync
keeps the public route offline until the next sync.
Use the private port forward to troubleshoot and keep the claim intact.

Stop the writer with `kubectl -n seerr scale deployment/seerr --replicas=0`.
Keep the application manual and the claim intact. Before a version rollback,
restore a consistent backup of the entire configuration, including SQLite
sidecars, to a clean volume with the matching image. Treat backups as secrets.
