# Aether media storage

The 22 TB XFS disk is mounted at `/var/mnt/storage` on `aether-02`. All disk clients run there. Prowlarr only needs API access and can run on either node. Keep each app's database and configuration on its own replicated Longhorn volume. The extra DNS search domains support the old short names. Use full service names in Prowlarr if the application cannot resolve them.

| Service | Port | HDD path and mount |
| --- | ---: | --- |
| SABnzbd | 8080 | `/var/mnt/storage/library/usenet` at `/data/usenet` for both incomplete and completed jobs |
| Prowlarr | 9696 | None |
| Sonarr | 8989 | `/var/mnt/storage/library` at `/data`, shows in `/data/media/tv` |
| Radarr | 7878 | `/var/mnt/storage/library` at `/data`, movies in `/data/media/movies` |

[Jellyfin](../applications/jellyfin/README.md) reads the media tree directly and keeps transcodes on the NUC SSD. Incomplete and completed downloads stay on the HDD. Keep a single mount for each importer so both download and destination paths share one filesystem. The static 1 TiB capacity values are for binding. All three claims use the same disk space. They do not replicate media.

## Operating the existing stack

The local claims are named `<app>-library-local`. Each is pre-bound to the same-named local volume with `Retain`, an empty storage class and node affinity for `aether-02`. The startup check and the app process use UID/GID 1000. Local mounts have no server-side user remapping. Avoid recursive ownership changes from root. If the mount or a required directory is missing, verify the Talos user volume `u-storage` before making changes. Never create a fallback library on the node SSD.

```bash
talosctl -n 192.168.1.126 mounts | grep '/var/mnt/storage$'
talosctl -n 192.168.1.126 ls /var/mnt/storage/library
bash infrastructure/tests/media-disk.sh
```

The disk test uses temporary pods and two hidden marker files to check the writable XFS mount and inode-preserving moves for both categories. It cleans up the markers and pods. Use `bash infrastructure/tests/media.sh` with the SABnzbd queue paused to check actual placement, mounts, API access and Jellyfin health.

For a storage switch, pause SABnzbd indefinitely and wait for repairs, unpacks and imports to finish. Keep the existing config claims. Test new disk claims before restarting anything. Block outbound SABnzbd traffic during the restart and confirm the queue is paused again before releasing the block. Sync one app at a time without pruning. Keep previous claims and their server until both tests and a real import have passed. If necessary, roll back the three deployments to their previous revision while the old mounts are available.

## Fresh restore only

Skip the following steps for a running installation. They assume fresh namespaces, the original private backup and manual sync. Prepare these directories on the verified HDD under `/var/mnt/storage/library`, owned by `1000:1000` with mode `0770` on new directories. Avoid recursive permission changes on an existing library.

- `media/{tv,movies}`
- `usenet/incomplete`
- `usenet/complete/{tv,movies,prowlarr}`

Keep the backup outside Git. Restoring monitored titles and history does not refill an empty library. Avoid bulk searches during recovery.

### 1. Check and restore privately

Use the Aether context, Python 3.9+, kubectl, jq, Helm, yq v4 and 1Password CLI. Download the four stopped appdata folders locally. Allow about 2 GiB of temporary disk space. Point `APPDATA` at their parent folder. Run from the repository root. Stop on any error.

```bash
python3 infrastructure/restore/media.py "$APPDATA"
```

This checks copies of the four databases with their journals, then checks the saved client keys, ports, paths and categories without printing keys. The restore excludes stale app PID and Finder files. It adds the public SABnzbd hostname to the allowlist on the copy. No database rows are edited.

Create the claims first. Test the download and import paths before transferring the backup.

```bash
bash infrastructure/restore/media.sh storage &&
bash infrastructure/tests/media-disk.sh &&
python3 infrastructure/restore/media.py "$APPDATA" --restore sabnzbd prowlarr sonarr radarr
```

Storage preparation needs fresh namespaces. It creates internal Services, restricted ingress, temporary outbound network policies and claims. The transfer uses one short-lived pod per empty config claim, checks every file by SHA-256 and leaves apps stopped. If interrupted, inspect the affected volume first. Never erase a claim to retry. Repeat `--restore` only for confirmed empty claims. If a folder named `.media-restore` exists, the interrupted staging tree needs review.

### 2. Start and test before merging

```bash
bash infrastructure/restore/media.sh private
```

This starts SABnzbd behind an outbound block and pauses it before starting the other apps. Their temporary policies allow cluster DNS and media connections. External indexer and news server errors are expected during this step. Keep the holds in place. The smoke test checks writable mounts, authenticated API connectivity between apps, Jellyfin health and the paused queue. Before the importers start, the script creates the movies, tv and prowlarr category directories on the mounted HDD. The test checks access as each app user and never submits a download.

Use local port forwards in separate terminals as needed.

```bash
kubectl -n prowlarr port-forward svc/prowlarr 9696:9696
kubectl -n sonarr port-forward svc/sonarr 8989:8989
kubectl -n radarr port-forward svc/radarr 7878:7878
kubectl -n sabnzbd port-forward svc/sabnzbd 8080:8080
```

- In Prowlarr → Settings → Apps, set the old Readarr sync level to **Disabled**. Keep the entry for later. Test the Sonarr and Radarr links.
- Check **Unmonitor Deleted Episodes** and **Unmonitor Deleted Movies** are off before rescanning. An empty root may defer file detection. Check both download client tests, the TV and movies categories and the existing Sonarr Jellyfin notification.
- Check SABnzbd's queue and schedule for old jobs and automatic resume actions. Confirm the TV and movie paths are relative to the completed directory. Leave the queue paused.

In Prowlarr, use `http://prowlarr.prowlarr.svc.cluster.local:9696` for the Prowlarr server and `http://sonarr.sonarr.svc.cluster.local:8989` or `http://radarr.radarr.svc.cluster.local:7878` for the corresponding application. Keep the existing API keys.

To test a live Newznab indexer, release only Prowlarr after the internal checks. This allows its outbound requests. Keep SABnzbd paused and blocked. Once this hold is removed, use the test script instead of repeating private startup.

```bash
bash infrastructure/tests/media.sh &&
kubectl -n prowlarr delete networkpolicy media-restore-hold --ignore-not-found
```

Test the indexer in Prowlarr, sync app indexers and retest in Sonarr and Radarr. Run Check Health in both apps.

### 3. Prepare admin sign-in and merge

After private checks pass, run the following command. It reruns the smoke test, creates missing `aether-<app>-oidc` Logins in the Aether vault and stages just those four ExternalSecrets in Authentik. Existing items with an unexpected username stop the process. Resolve any error before merging so the worker can mount the credentials.

```bash
bash infrastructure/restore/media.sh clients
```

Merge the combined PR only after these checks. Leave the four individual drafts unmerged. Gateway, dashboard-access and Authentik sync automatically. The four app syncs are manual. Their private policies still block Envoy at this point. Check the [dashboard controls](../infrastructure/configs/dashboard-access/README.md) before granting Envoy access.

```bash
kubectl -n argocd get applications gateway dashboard-access authentik sonarr radarr prowlarr sabnzbd
kubectl -n authentik rollout status deployment/authentik-worker --timeout=5m
kubectl -n authentik get httproute,securitypolicy
kubectl -n networking get securitypolicy dashboard-deny
for app in sonarr radarr prowlarr sabnzbd; do
  curl -fsS "https://auth.lucurlings.nl/application/o/aether-$app/.well-known/openid-configuration" |
    jq -e --arg issuer "https://auth.lucurlings.nl/application/o/aether-$app/" '.issuer == $issuer'
  curl -fsS -o /dev/null -w '%{http_code} %{redirect_url}' "https://$app.lucurlings.nl/" |
    grep -Eq '^30[2378] https://auth[.]lucurlings[.]nl/application/o/authorize/' &&
    echo "$app redirects to Authentik"
done
```

Wait for accepted routes, resolved references and accepted policies. Each unauthenticated request should redirect to the expected Authentik origin. Also check a non-admin is denied. These apps rely on the external proxy for browser authentication. Keep each dashboard behind its own protected HTTPRoute on the shared HTTPS listener. Never list a media dashboard under `directRoutes`.

Sync **one media app at a time** in Argo CD without pruning. Review the diff, especially the separate `dashboard.yaml` ingress allowance for Envoy. Stop on any claim replacement. Verify private-window admin access, anonymous denial on the UI and API, denial for a non-admin and actual UI actions. The gateway strips cookies and authorization headers before forwarding. Confirm the restored external authentication mode works, including SABnzbd's UI.

### 4. Release holds manually

When ready to let the Arr apps contact their indexers, leave SABnzbd blocked and run the following commands. Monitor the queue because scheduled tasks may add jobs.

```bash
for app in prowlarr sonarr radarr; do
  kubectl -n "$app" delete networkpolicy media-restore-hold --ignore-not-found || break
done
```

Test the indexer in Prowlarr and the synced clients. Review the queue once more. The following step enables outbound SABnzbd traffic. Confirm it is paused immediately before releasing it.

```bash
bash infrastructure/tests/media.sh &&
kubectl -n sabnzbd delete networkpolicy media-restore-hold
```

Use **Resume** in SABnzbd when ready. Verify one import reaches Jellyfin before considering further searches.

### Stop or roll back

To block a dashboard immediately, delete only its Envoy allowance, for example `kubectl -n sonarr delete networkpolicy sonarr-dashboard`. Keep the internal ingress policy and manual sync mode. To stop the apps, scale their deployments to zero and keep all claims and namespaces. Do not resync until the issue is resolved. Restore onto fresh claims from the original backup if an app migrated its database.
