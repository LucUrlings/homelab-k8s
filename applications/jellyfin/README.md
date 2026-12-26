# Jellyfin

One writer with a `Recreate` rollout. Internal address `http://jellyfin.jellyfin.svc.cluster.local:8096`. The public URL is [jellyfin.lucurlings.nl](https://jellyfin.lucurlings.nl). Envoy terminates TLS. Jellyfin handles user sessions for the web, apps and TVs.

## Local media library

Jellyfin runs on `aether-02` alongside the USB HDD and Intel GPU. The local PV maps the existing XFS directory `/var/mnt/storage/library/media` to `/data/media` read-only. Sonarr and Radarr write directly to the same tree on the NUC. Loss of the NUC or disk interrupts playback.

The PV and PVC use `ReadWriteOnce` for single-node binding. The pod sets `readOnly: true` on both the claim reference and the container mount. Keep the claim pre-bound with an empty storage class and `Retain`. The 1 TiB binding value neither allocates space nor enforces a quota.

Before syncing, verify that the media HDD is mounted and the directory exists. Never create a substitute on the SSD.

```bash
talosctl -n 192.168.1.126 mounts | grep '/var/mnt/storage$'
talosctl -n 192.168.1.126 ls /var/mnt/storage/library/media
```

## Restore and start

1. For a fresh restore, take down the public route first. Match the image to the backup and set the deployment to zero before syncing. Verify both claims are bound. The 16 GiB `jellyfin-config` claim uses Longhorn. The `jellyfin-library` claim uses the pre-bound local PV.
2. With the old app stopped, copy the contents of `appdata/jellyfin/` into the root of that claim. Keep the original archive intact, include hidden files and any SQLite WAL and SHM files, and verify the copy. The pod mounts this at `/config`. The LinuxServer entrypoint starts as root and drops to UID and GID 1000. Verify ownership and initialization under the baseline policy.
3. Verify the restore, HDD and Quick Sync. Starting with an empty media tree can remove old library entries. Keep the offline backup. Set `replicas` to one and sync the Deployment before the HTTPRoute. Use `kubectl -n jellyfin port-forward svc/jellyfin 18080:8096` to test locally. Keep credentials and recovered config outside Git.

Restore the full configuration including users, watch state, metadata, plugins and SQLite sidecars. Keep the existing `/data/media` paths. Keep metadata writes on the config volume. Set the transcode path to `/cache/transcodes`, a 16 GiB disk-backed `emptyDir` on the NUC SSD. Test direct play first.

Once running, verify the pod is on `aether-02` and its media mount reports `xfs ro`.

```bash
kubectl -n jellyfin get pods -o wide
kubectl -n jellyfin exec deployment/jellyfin -- grep ' /data/media xfs ro,' /proc/mounts
```

## Intel Quick Sync

Talos supplies the i915 driver on `aether-02`. The [standalone Intel plugin](https://github.com/intel/intel-device-plugins-for-kubernetes/tree/v0.37.3/deployments/gpu_plugin/base) runs only there. Its dedicated namespace permits host paths for DRM discovery and registration with kubelet and CDI. The plugin container drops all capabilities. Jellyfin keeps its baseline policy and requests one `gpu.intel.com/i915` device. If registration fails the pod stays pending.

Keep Jellyfin at zero replicas during recovery. Once Argo CD has synced `intel-gpu`, run this check from the repository root with kubectl, jq and yq v4.

```bash
bash infrastructure/tests/jellyfin-qsv.sh
```

The check uses the pinned Jellyfin image, bypasses the server entrypoint and runs the bundled FFmpeg as UID 1000 with the render device group. It encodes and decodes synthetic H.264 frames using Quick Sync. It mounts no claims and releases the GPU by deleting the test pod. The LinuxServer entrypoint handles device groups during normal startup.

Once private playback is ready, check Dashboard → Playback → Transcoding for Intel Quick Sync and `/dev/dri/renderD128`. Force a lower playback bitrate and check the Jellyfin FFmpeg log for `h264_qsv`. Test other codecs and HDR tone mapping separately.

To roll back, close any active route and stop the new writer. Recover a clean pre-migration copy before restarting an older release. Keep all claims.

## Release controls

The parent app tracks `main`. This child requires a manual sync and reads only top-level YAML. Review the diff before syncing, including resources that can be created while replicas are zero. Sync again after each intentional change in Git. Leave automatic pruning off during recovery.

### Publishing

Check the remote access settings for all existing accounts. Keep a working local admin login in 1Password. In Dashboard → Networking, review the old LAN ranges and set [Known Proxies](https://jellyfin.org/docs/general/post-install/networking/reverse-proxy/) to the current Envoy data plane pod IPs. Recheck after Envoy rollouts. Avoid trusting the whole pod network or using IP-based login exemptions.

```bash
kubectl -n envoy-gateway-system get pods -l gateway.lucurlings.nl/proxy=envoy -o wide
```

Sync the full application to publish the HTTPS route. Confirm the Gateway reports `Accepted` and `ResolvedRefs`. Verify an anonymous request to `/Users` is refused and check login from outside the LAN. To take Jellyfin offline publicly, remove the HTTPRoute in Git and explicitly prune only that route. Keep the claims.

## Authentik sign-in

Use [K0lin's SSO Authentication v5.1.1](https://github.com/K0lin/jellyfin-plugin-sso/releases/tag/v5.1.1)
on Jellyfin 12.4. The plugin and its account links live on `jellyfin-config`.
Git manages the [Authentik provider](../../infrastructure/configs/dashboard-access/)
and mounts the 1Password secret for setup. The plugin persists its own copy
of the secret. Protect backups and update that copy whenever the secret rotates.

### Installation and migration

1. Confirm local administrator sign-in in a separate browser. Keep the password
   form visible and preserve the original accounts and configuration claim.
2. Add the [release manifest](https://raw.githubusercontent.com/k0lin/jellyfin-plugin-sso/manifest-release/manifest.json)
   in **Dashboard → Plugins → Repositories**. Install **SSO Authentication** by
   K0lin. Verify the GUID `505ce9d1-d916-42fa-86ca-673ef241d7df` and restart
   Jellyfin to load the plugin when needed.
3. Before removing the previous OIDC plugin, confirm the existing Authentik
   identity has already signed into its linked account. Match the exact issuer,
   client ID, claimed subject and local Jellyfin user ID. Transfer only the
   verified link. Never use a pending link, an email or a username as proof of
   identity. Keep both plugins' account data out of Git.
4. Confirm the Authentik blueprint has applied the exact redirect URI below.
   Configure K0lin and verify the saved identity link before trying a normal
   login. Without a link the plugin may adopt a same-name user or create one.
5. Retire the previous plugin, its repository and its managed login button.
   Restart Jellyfin during a playback break. Leave the configuration volume,
   old link file and existing local users intact.

### Provider settings

| Setting | Value |
| --- | --- |
| Provider | `authentik` |
| OIDC endpoint | `https://auth.lucurlings.nl/application/o/jellyfin/` |
| Client ID | Username in the Aether vault's `jellyfin-oidc` Login |
| Client secret | Password of the same Login, mounted at `/etc/jellyfin-oidc/client-secret` |
| Scopes | `openid profile email` |
| Username claim | `preferred_username` |
| Scheme override | `https` with no port override |
| New path | Enabled |
| Callback | `https://jellyfin.lucurlings.nl/sso/OID/redirect/authentik` |
| HTTPS, issuer and endpoint validation | Enabled |
| Enable Authorization by Plugin | On after the Authentik mapping is active |
| Preserve Existing Admin Permissions | Off after verifying the admin role |
| Roles | `viewer` |
| Admin Roles | `jellyfin-admin` |
| Role Claim | `jellyfin.roles` |
| Enable All Folders | Off |
| Enable Role-Based Folder Access | On |
| Default authentication provider override | Empty |

K0lin uses the username claim as both a link key and the initial name of new
accounts. It can adopt an existing same-name local account. Keep username
self-service disabled. Check new names against all local accounts and links
without regard to case. Never reuse names. Before renaming an Authentik user,
plan a corresponding link update against the original Jellyfin ID.

For the switch from `sub`, match the existing subject to one active Authentik
user and check the actual profile claim. Add that exact username as an alias
for the original Jellyfin ID in the **same configuration update** as the claim
change. Retain the old subject link for fallback. Two keys pointing at the
same ID are one account. Keep the local admin name reserved in Authentik.
Do not unlink, create a second user or change the issuer, subject mode,
download permissions or Live TV role lists.

### Library access

1. After `dashboard-access` syncs, check that the Jellyfin provider in Authentik
   includes **Aether Jellyfin library roles** alongside the default profile
   mapping. Under **Directory → Groups → Jellyfin Full Access → Users**, add
   only the people who should see all libraries. Use direct membership.
2. Verify the linked administrator receives `viewer` and `jellyfin-admin` from
   direct membership in `authentik Admins`. Keep a local admin session open.
   Migrate the existing `authentik` provider as described above. Under **Folder
   Role Mapping**, assign **Movies** and **Shows** to `viewer`. Assign **Books**
   and **Youtube Videos** to `extra-libraries`. Save and restart Jellyfin
   during a playback break as directed by the plugin.
3. Sign in through Authentik in a private window. Verify the original user ID,
   admin access and history. Check a regular account sees Movies and Shows.
   Full library access alone grants no administrator rights.

Admin rights follow direct membership in `authentik Admins` on each SSO login.
Removal does not immediately revoke existing sessions. Revoke active sessions
and remove local admin rights explicitly if access must end immediately.

K0lin applies these settings on SSO login. Password-only accounts keep their
settings. Require `viewer` so a missing claim rejects the login before changing
the user's libraries. The plugin maps library IDs. Update `extra-libraries`
when adding or recreating a private library. Leave **Enable All Folders** off
because it applies to every SSO user.

### Login button

Add the following form to the login disclaimer, preserving unrelated branding.

```html
<form action="https://jellyfin.lucurlings.nl/sso/OID/start/authentik" method="get">
  <button type="submit" class="raised block emby-button button-submit">Sign in with Authentik</button>
</form>
```

Test in a private browser window. Verify the original profile, history and admin
access, then sign in separately with a local password. The plugin documents
support for web and Quick Connect. Direct sign-in in Jellyfin Mobile on iOS is
unconfirmed. To roll back, use local admin sign-in, remove the form, disable
K0lin, restore the previous provider callback and plugin, and verify the original
link before enabling its button.
