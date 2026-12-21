# Jellyfin

One writer with a `Recreate` rollout. Internal address `http://jellyfin.jellyfin.svc.cluster.local:8096`. The public URL is [jellyfin.lucurlings.nl](https://jellyfin.lucurlings.nl). Envoy terminates TLS. Jellyfin handles user sessions for the web, apps and TVs.

## Local media library

Jellyfin runs on `aether-02` alongside the USB HDD and Intel GPU. The local PV maps the existing XFS directory `/var/mnt/storage/library/media` to `/data/media` without going through NFS. The importers write to this same tree over NFS. Jellyfin can read existing media while Ganesha is down. Loss of the NUC or disk interrupts playback.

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

Use [aussierk's SSO-OIDC-Authentication v2.2.0.0](https://github.com/aussierk/jellyfin-plugin-oidc/releases/tag/v2.2.0.0)
with Jellyfin 12.4. The plugin and account links live on `jellyfin-config`.
Git manages the [Authentik registration](../../infrastructure/configs/dashboard-access/)
and secret mount. Plugin installation and account linking are manual.

### Prepare and sync

1. Test local administrator sign-in. Keep that session open during setup. If the previous
   **Single Sign-On** plugin is installed, uninstall it and remove its **lolerskatez**
   repository in Dashboard → Plugins. Restart the deployment and confirm both are gone
   before mounting the OIDC secret. Keep the configuration claim and users.
2. Under **Dashboard → Plugins → Repositories**, add the [stable manifest](https://raw.githubusercontent.com/aussierk/jellyfin-plugin-oidc/main/manifest.json).
   In **Catalog → Authentication**, verify the owner, plugin name and release before
   installing. Review other releases before upgrading.
3. After merge, wait for the `onepassword` and `dashboard-access` applications to sync.
   Confirm the existing provider in Authentik lists the exact authorization redirect
   `https://jellyfin.lucurlings.nl/sso/OIDC/Callback/authentik`.
   The [native blueprint](../../infrastructure/configs/dashboard-access/#operations) may take time to apply.
   Keep the existing provider and client ID.
4. Wait for the secret before manually syncing Jellyfin in Argo CD. Review the diff
   and leave pruning off. The new volume triggers a single-pod restart and loads
   the installed plugin. This briefly interrupts playback.

```bash
kubectl -n jellyfin wait --for=create externalsecret/jellyfin-oidc --timeout=5m
kubectl -n jellyfin wait --for=condition=Ready externalsecret/jellyfin-oidc --timeout=5m
```

After the sync, check the file as the service user without printing its contents.

```bash
kubectl -n jellyfin rollout status deployment/jellyfin --timeout=5m
kubectl -n jellyfin exec deploy/jellyfin -- s6-setuidgid abc sh -c \
  'test -r /etc/jellyfin-oidc/client-secret && test -s /etc/jellyfin-oidc/client-secret' &&
  echo "Jellyfin can read the OIDC secret"
```

### Configure in Jellyfin

Open **Dashboard → Plugins → SSO-OIDC-Authentication**.
Before enabling the provider, set **Server Base URL** to `https://jellyfin.lucurlings.nl`.
Keep the password form visible. Leave automatic branding enabled to add a web login button.

- In **General**, turn off **Auto-create users**, **Migrate local users to SSO** and
  **Link existing users by verified email**.
- Under **Role Mappings**, turn off **Manage user policy** to preserve existing
  permissions, administrator status and library access. Save these settings.
- Under **Providers**, add the provider below. Leave display name sync, profile image
  sync and trusted email linking off. Use **Test Connection**, then save.

| Field | Value |
| --- | --- |
| Provider ID | `authentik` |
| Display name | Authentik |
| Issuer URL | `https://auth.lucurlings.nl/application/o/jellyfin/` |
| Client ID | Username from the existing `jellyfin-oidc` Login in the Aether vault |
| Client Secret | Leave blank |
| Client Secret File | `/etc/jellyfin-oidc/client-secret` |
| Scopes | `openid profile email` |
| Username Claim | `preferred_username` |
| Role Claim Path | `groups` |

### Link one account

In [General → Link Existing Accounts](https://github.com/aussierk/jellyfin-plugin-oidc/blob/v2.2.0.0/CONFIGURATION.md#linking-an-existing-account),
select the existing Jellyfin user and Authentik. Enter the exact **IdP username**
sent by Authentik. Confirm ownership first, since the next sign-in with that username
claims the pending link. Choose **Link Account** and immediately sign in with that
identity from a fresh private browser window. Check the original profile, history,
administrator permissions and user count. Test the password login separately.
Other local accounts keep their existing sign-in.

For later onboarding, review access and library defaults before allowing automatic
creation. The Authentik application accepts regular users. With policy management
off, new accounts inherit Jellyfin's defaults.

To undo a link use **Remove Link** and revoke any unwanted sessions separately.
To disable SSO, keep local sign-in working, disable the provider, remove the managed
login button and save. Uninstall the plugin and remove its repository if retiring
it. Restart the deployment. Keep both claims and the original accounts.
