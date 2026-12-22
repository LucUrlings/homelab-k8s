# Shared media on Aether

Only the NFS server and Jellyfin require the Intel NUC. The server needs its USB disk and Jellyfin reads the HDD directly and can use the Intel GPU for Quick Sync. Let Kubernetes place the other media apps on either node. Keep each app's database and configuration on its own replicated Longhorn volume.

NFS-Ganesha exports only `/var/mnt/storage/library` as `/library`. The client is the node's kernel. Both nodes use the same internal Service IP `10.96.0.49` on TCP 2049. Static volumes use NFSv4.1 with hard mounts. Reserve this IP before binding the app volumes. A change to the server field requires replacing the PV definitions.

| App | NFS path | Mount | Access |
| --- | --- | --- | --- |
| Radarr, Sonarr | /library | /data | Read/write |
| SABnzbd | /library/usenet | /data/usenet | Read/write |
| LazyLibrarian | /library | Selected subdirectories | Read/write |

SABnzbd writes directly to the HDD. Set `download_dir` to `/data/usenet/incomplete` and `complete_dir` to `/data/usenet/complete`. Keep category folders relative to the completed directory. Both paths use the same NFS mount. Jellyfin mounts `/var/mnt/storage/library/media` as `/data/media` through a read-only local volume on the NUC. Its transcodes use the NUC SSD at `/cache/transcodes`.

Use a single mount for each importer so moves between downloads and media stay on one filesystem. Give the apps UID and GID 1000. All client identities including root map to this account. The share trusts cluster nodes. Cilium limits incoming connections to node identities. Restrict permission to create pods with arbitrary NFS mounts. A read-only client mount protects against accidental writes by that app.

## Disk preparation

Prepare these directories once on the verified XFS disk on `aether-02`.
Keep them on the HDD so an empty mount point cannot serve as the export.

| Directory under `/var/mnt/storage` | Owner | Mode | Purpose |
| --- | --- | --- | --- |
| `library` | `1000:1000` | `0770` | Media and downloads |
| `.ganesha` | `0:0` | `0700` | Private NFSv4 recovery state |

Under `library`, give the same media ownership and permissions to the subdirectories.

- `media/{movies,tv,books,audiobooks}`
- `usenet/incomplete` and `usenet/complete/{audio,books,movies,tv,prowlarr}`
- `torrents/complete`

Kubernetes requires both host directories to exist before Ganesha starts.
This checks directory presence only. If either is missing, verify `u-storage`
and its mount with Talos before creating anything. Never create these paths
on the underlying SSD.

## Operations

- Keep this namespace dedicated to Ganesha. Pod Security permits the host directory and the VFS file-handle capability. The container runs with selected capabilities and without a service account token.
- Losing the NUC or disk interrupts media access on every node. Hard mounts can block until recovery. Stop media clients before planned NUC maintenance. A single shared disk provides no replication.
- After Argo CD syncs, run `kubectl -n nfs rollout status deployment/nfs` and check `kubectl -n nfs get pods,service -o wide`. Run `bash infrastructure/tests/nfs.sh` to test a write and rename from the Ryzen and NFS reads from the NUC before starting any applications. Verify the direct Jellyfin mount separately using the Jellyfin setup guide.
