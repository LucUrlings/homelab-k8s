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

The [native blueprint](../../infrastructure/configs/dashboard-access/) registers the confidential client. The Authentik application is open to authenticated users. Jellyfin controls account creation, library access and permissions. Keep the normal Jellyfin login visible.

1. In Dashboard → Plugins → Repositories add the [community Single Sign-On repository](https://raw.githubusercontent.com/lolerskatez/jellyfin-plugin-sso/main/manifest.json) by `lolerskatez`. Install **Single Sign-On** from the catalog (0.1.0.8 for Jellyfin 12.4). Restart the Jellyfin pod. The plugin and settings live on the private config volume.
2. Before enabling the provider, require administrator approval for new users and set username conflicts to **Pending**. Leave administrator mappings and role sync off. Keep the existing Jellyfin permissions.
3. Set the public base URL override to `https://jellyfin.lucurlings.nl`. Add the OIDC provider **Authentik** with slug `authentik`, issuer `https://auth.lucurlings.nl/application/o/jellyfin/`, scopes `openid profile email`, PKCE and `client_secret_post`. Copy the username and password from the **jellyfin-oidc** Login in the Aether vault into the client ID and secret fields. Test discovery. The strict callback is `https://jellyfin.lucurlings.nl/sso/callback/authentik`.
4. **Before the first SSO login**, sign in at the public URL with the existing Jellyfin account. In that browser open [Link account](https://jellyfin.lucurlings.nl/sso/link) and authenticate with the intended Authentik account. Verify the link in **Links**, then test SSO in a private window. Do this for each existing user who wants SSO. A matching name or email alone does not link accounts.
5. For new users, review default library, download and remote access permissions. Keep approval on to review first logins under **Pending**. To create standard profiles automatically on first login, enable auto-provisioning and turn off approval only when every Authentik user should receive those permissions. Keep collisions pending. This does not enable public registration in Authentik.
6. After testing, to enforce passwords only for legacy users, enable the plugin's SSO-only policy for **auto-provisioned SSO users**, keep **Also block linked local users** and **Hide local login** off, and allowlist a tested local administrator for recovery. Linking alone keeps the existing password valid. New SSO users can authorize compatible TV apps with [Quick Connect](https://jellyfin.lucurlings.nl/sso/quickconnect).

See the [plugin configuration and recovery options](https://github.com/lolerskatez/jellyfin-plugin-sso/blob/main/docs/configuration.md). To undo a link use the plugin's Links tab while signed in as an administrator. Keep the issuer, client ID and provider slug stable. Rotate the secret in 1Password and update the plugin when the worker receives the new secret.
