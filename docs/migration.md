# Docker to Aether migration

Planning snapshot · 15 December 2026

Move one service at a time. Keep Docker serving the remaining apps and leave wildcard DNS pointing at the old server until each route is ready.

## Capacity

The Docker host runs 50 containers. Its SSD uses 298 GiB, but the estimated active data is about 105 GiB without Devstation or 126–133 GiB with it. About 132 GiB of SSD usage still needs attribution. Some of it may overlap those estimates. Check inactive databases, unreferenced volumes and nested Docker storage before retiring the host.

| Workload | Proposed initial allocation |
| --- | ---: |
| Watchtower PostgreSQL (93.2 GiB today) | 150 GiB |
| Shared PostgreSQL (4.2 GiB today) | 20 GiB |
| Application state | 20 GiB |
| Devstation home and workspaces | 40 GiB |
| Minecraft | 5 GiB |
| Optional build and model caches | 50 GiB |
| **Total with caches** | **285 GiB** |

The first node has roughly 332 GiB of nominal Longhorn scheduling capacity. These estimates assume one copy and exclude snapshots, additional replicas and restore staging. Keep dumps off the target NVMe where possible. Measure peak RAM before moving heavy workloads onto the current 16 GB node. The three-node plan is 32 + 16 + 16 GB.

## Storage plan

Use Longhorn for NVMe volumes and keep the media disk separate.

- **`longhorn-local`** is the default for the shared CloudNativePG cluster. Let PostgreSQL handle database replication. Give Bugsink, Umami and Aveon individual databases and roles in the shared cluster.
- **`local-nvme`** provides the dedicated [Watchtower database](../applications/watchtower/postgres-native.md) on the Ryzen. The nightly dump goes to the i3 HDD.
- **`longhorn`** is for application state such as Jellyfin configuration and Minecraft worlds. Start with one replica and increase selected volumes to two on separate nodes once capacity allows.
- **Media** now uses the 22 TB XFS disk on `aether-02` at `/var/mnt/storage`. The old ext4 media library was discarded. Mount `library/media` read-only for Jellyfin, `library/usenet` for SABnzbd and `library` for each importer, all directly on the NUC. Prowlarr can run on either node. Losing the NUC interrupts access for every client. Follow the [media restore guide](media.md) before merging or syncing the four media apps.

## Migration checklist

- [x] Verify strict-local provisioning and check the data checksum after recreating the pod.
- [ ] Confirm no claims or volumes depend on OpenEBS, retire its provisioner and verify that only `longhorn-local` is the default.
- [ ] Add Metrics Server and measure peak usage. Set up Tinyauth with Google login and test Envoy routes before changing public traffic.
- [ ] Check Backblaze B2 costs and retention. Restore a Longhorn backup and a PostgreSQL backup into isolated test workloads before moving real data.
- [ ] Start with the website and Atlas. Rehearse a small PostgreSQL logical restore with Umami, then migrate Aveon and Bugsink. Check extensions and Redis state.
- [ ] Test local HDD permissions, imports and Jellyfin hardware acceleration. Stop SQLite writers before the final copy. Move Minecraft separately. Verify MinIO storage support and Time Machine discovery before moving the HDD.
- [ ] Rehearse and time the Watchtower restore with `pg_stat_statements`. Pause writers and schedulers, reconcile RabbitMQ queues and MinIO objects, restore the final database and run migrations before restarting workers.
- [ ] Move Devstation and CI runners last. Check for local-only images, nested volumes and workspaces before discarding build caches.

For each cutover, verify data and login before switching traffic. Keep the old copy offline for rollback. If the new service accepts writes, reconcile them before switching back. Only repurpose the Docker SSD after reviewing unclassified data and verifying independent backups.
