# Jellyfin

One writer with a `Recreate` rollout. Internal address `http://jellyfin.jellyfin.svc.cluster.local:8096`. The image digest is a review candidate. Match it to the original build before opening an existing database, especially if the tag is `latest`.

## Shared library

Before first sync replace `nfs.aether.invalid` and confirm the NFSv4.1 path `/library/media` in `library.yaml`. Use an address resolvable by both Talos hosts. The proposed export `/library` maps to a dedicated media and downloads tree on the storage host. It must exclude Watchtower, Time Machine, credentials and unrelated folders. This draft never prepares or formats a drive.

Restrict the export to trusted nodes, keep root squashing and verify each mount from both nodes with UID and GID 1000. Prepare all directories in advance. The 1 TiB static binding value is bookkeeping for Kubernetes. Actual capacity is shared and controlled on the server. Losing the server interrupts access on every node.

| NFS directory | Container path | Access |
| --- | --- | --- |
| `/library/media` | `/data/media` | Read only |

## Restore and start

1. Check the image and storage, then manually sync the Argo CD application with the deployment at zero. Verify the `jellyfin-config` Longhorn claim (16Gi) is bound.
2. With the old app stopped, copy the contents of `appdata/jellyfin/` into the root of that claim. Keep the original archive intact, include hidden files and any SQLite WAL and SHM files, and verify the copy. The pod mounts this at `/config`. The LinuxServer entrypoint starts as root and drops to UID and GID 1000. Verify ownership and initialization under the baseline policy.
3. After the restore, change `replicas` to one in Git and sync. Use `kubectl -n jellyfin port-forward svc/jellyfin 18080:8096` to test locally. Keep credentials and recovered config outside Git.

Restore the full configuration including users, watch state, metadata, plugins and SQLite sidecars. Keep the existing `/data/media` paths. Confirm the library is present before letting a scan run. The media export is read-only, so move metadata writes to the config volume. Set the transcode path to `/cache/transcodes` and test direct play first.

The base deployment uses software decoding. Disable any restored hardware acceleration settings until the Intel GPU is advertised. For Quick Sync, check that a node reports `gpu.intel.com/i915`, merge `hardware/quick-sync.yaml` into the Deployment as a strategic merge patch and inspect access to the render device inside the pod. Verify the actual render group and iHD support before enabling QSV. The old Docker group number and OpenCL mod are machine specific. This option restricts scheduling to GPU nodes. Check CPU use, subtitles and hardware transcoding with a real client.

To roll back, close any active route and stop the new writer. Recover a clean pre-migration copy before restarting an older release. Keep all claims.

## Release controls

The parent app tracks `main`. This child requires a manual sync and reads only top-level YAML. Review the diff before syncing, including resources that can be created while replicas are zero. Sync again after each intentional change in Git. Leave automatic pruning off during recovery.

### Optional public access

Proposed hostnames are `jellyfin.lucurlings.nl`. Complete setup, review remote user permissions and verify real TV and mobile sign-ins. Keep native authentication so streaming clients can connect. Check the trusted proxy settings.

After private testing, add `gateway.lucurlings.nl/allow: "true"` to the managed namespace labels in the Argo CD Application and move `exposure/route.yaml` beside `service.yaml` in a reviewed change. Sync and check `Accepted` and `ResolvedRefs`. Verify an anonymous client sees only the intended pages. To close public access, remove the route from Git and explicitly prune that HTTPRoute before removing the label.
