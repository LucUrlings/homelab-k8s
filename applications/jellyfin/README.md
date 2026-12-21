# Jellyfin

One writer with a `Recreate` rollout. Internal address `http://jellyfin.jellyfin.svc.cluster.local:8096`. The image digest is a review candidate. Match it to the original build before opening an existing database, especially if the tag is `latest`.

## Local media library

Jellyfin runs on `aether-02` alongside the USB HDD and Intel GPU. The local PV maps the existing XFS directory `/var/mnt/storage/library/media` to `/data/media` without going through NFS. The importers write to this same tree over NFS. Jellyfin can read existing media while Ganesha is down. Loss of the NUC or disk interrupts playback.

The PV and PVC use `ReadWriteOnce` for single-node binding. The pod sets `readOnly: true` on both the claim reference and the container mount. Keep the claim pre-bound with an empty storage class and `Retain`. The 1 TiB binding value neither allocates space nor enforces a quota.

Before syncing, verify that the media HDD is mounted and the directory exists. Never create a substitute on the SSD.

```bash
talosctl -n 192.168.1.126 mounts | grep '/var/mnt/storage$'
talosctl -n 192.168.1.126 ls /var/mnt/storage/library/media
```

## Restore and start

1. Check the image and storage, then manually sync the Argo CD application with the deployment at zero. Verify both claims are bound. The 16 GiB `jellyfin-config` claim uses Longhorn. The `jellyfin-library` claim uses the pre-bound local PV.
2. With the old app stopped, copy the contents of `appdata/jellyfin/` into the root of that claim. Keep the original archive intact, include hidden files and any SQLite WAL and SHM files, and verify the copy. The pod mounts this at `/config`. The LinuxServer entrypoint starts as root and drops to UID and GID 1000. Verify ownership and initialization under the baseline policy.
3. After verifying the restore, media availability and Quick Sync, change `replicas` to one in Git and sync. Use `kubectl -n jellyfin port-forward svc/jellyfin 18080:8096` to test locally. Keep credentials and recovered config outside Git.

Restore the full configuration including users, watch state, metadata, plugins and SQLite sidecars. Keep the existing `/data/media` paths. Confirm the library is present before letting a scan run. Keep metadata writes on the config volume. Set the transcode path to `/cache/transcodes`, a 16 GiB disk-backed `emptyDir` on the NUC SSD. Test direct play first.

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

### Optional public access

Proposed hostnames are `jellyfin.lucurlings.nl`. Complete setup, review remote user permissions and verify real TV and mobile sign-ins. Keep native authentication so streaming clients can connect. Check the trusted proxy settings.

After private testing, add `gateway.lucurlings.nl/allow: "true"` to the managed namespace labels in the Argo CD Application and move `exposure/route.yaml` beside `service.yaml` in a reviewed change. Sync and check `Accepted` and `ResolvedRefs`. Verify an anonymous client sees only the intended pages. To close public access, remove the route from Git and explicitly prune that HTTPRoute before removing the label.
