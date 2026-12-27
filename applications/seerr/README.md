# Seerr

Run one writer on either node. The 2 GiB Longhorn claim at `/app/config`
stores SQLite, settings, sessions and integration credentials. Media stays
on the NUC. Seerr reaches the media apps over their internal APIs without
mounting the HDD.

This is a private trial of the pinned [OIDC preview](https://github.com/seerr-team/seerr/tree/0aa680565233bcfd67bfa4bce5b12f9f89f134da).
The preview has its own database migrations. Keep the previous backup
untouched and start fresh. Review the image revision before any update.

## Private setup

Argo CD registers a manual application. The first sync starts a new server.
This change installs no HTTPRoute and does not allow the namespace to attach
one. Stop if a previous Seerr namespace or claim already exists.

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
2. Sync Seerr without pruning. Wait for the claim and Deployment.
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
choose the existing profiles and root folders. Keep new users on **Request**
only. Leave automatic approvals and automatic searches off during testing.

## Identity and release

Before deploying, create the `seerr-oidc` Login in the Aether vault and
sync the matching ExternalSecret in `authentik`. Verify the worker has
loaded the new client and only the owner belongs to `Seerr Admins`.
Use the provider slug `authentik`, issuer
`https://auth.lucurlings.nl/application/o/seerr/` and application URL
`http://127.0.0.1:15055`. The two strict callbacks end in `/login` and
`/profile/settings/linked-accounts`. Keep new OIDC accounts off until the
owner is linked. Configure Seerr after the owner has signed in through Jellyfin.
Use `openid profile email`. Link from the signed-in owner's **Linked Accounts**
page first. A normal OIDC login can create a separate account. This preview
keeps administrator rights in Seerr. Check the owner ID, a regular user's
request-only permissions and the login flow privately before exposing anything.

After linking the owner, allow all Authentik users to sign in and enable
new OIDC accounts. Test with a regular user. Their request should stay
pending and they should have no approval or admin rights. Seerr manages
permissions locally, independently of membership in `Seerr Admins`.

Keep the application private until a separate reviewed release for
`seerr.lucurlings.nl`. Preserve the session cookies and verify the HTTPS
callbacks, trusted proxy and gateway policy before opening access.

## Recovery

Stop the writer with `kubectl -n seerr scale deployment/seerr --replicas=0`.
Keep the application manual and the claim intact. Before a version rollback,
restore a consistent backup of the entire configuration, including SQLite
sidecars, to a clean volume with the matching image. Treat backups as secrets.
