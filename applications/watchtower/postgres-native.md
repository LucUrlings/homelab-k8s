# Watchtower PostgreSQL on native Ryzen storage

The [Cluster](postgres.yaml) requests one PostgreSQL instance. The intended
primary is `watchtower-postgres-2` on `aether-01`. Its [retained local PV](storage.yaml)
uses `/var/mnt/watchtower-pg/data` on the Ryzen NVMe. The 170 GiB XFS quota
limits database usage. Other consumers of `/var` can still exhaust free space.

## Check the live source and backup

The application and the 04:00 Europe/Amsterdam [nightly dump](../../infrastructure/backups/README.md)
connect through `watchtower-postgres-rw`. Check the live primary, the ready
endpoint, the backing claim and the Job settings together. A failover can
change the source without changing the schedule. The i3 runs the client
and stores the dump in MinIO on its 22 TB HDD.

```bash
(
  set -euo pipefail
  watch_pg() { kubectl --context admin@aether -n watchtower "$@"; }
  watch_pg get clusters.postgresql.cnpg.io watchtower-postgres
  watch_pg get endpointslices.discovery.k8s.io -l kubernetes.io/service-name=watchtower-postgres-rw -o json |
    jq -r '.items[].endpoints[] | select(.conditions.ready == true) | .targetRef.name'
  watch_pg get pvc watchtower-postgres-2
  watch_pg get cronjob watchtower-postgres-backup -o json |
    jq '.spec | {schedule, timeZone, client: (.jobTemplate.spec.template.spec |
      {nodeSelector, env: [.containers[].env[] | select(.name == "PGHOST" or .name == "RESTIC_REPOSITORY") | {name, value}]})}'
)
```

The next successful scheduled run retains one verified dump by default.
Readback checks that the archive decodes. Test recovery in an isolated
database before relying on a restore procedure.

## Retire the temporary Longhorn standby

1. Keep the five marketplace and image queues paused. Leave Watchtower on
   manual sync. Check two ready instances, the current and target primary,
   the primary lease and the only ready read/write endpoint. All must point
   to instance 2. Check both pods' role labels and serials. Verify the native claim and its PV, healthy replication to
   instance 1, application access, recent post-switch dump readback on the
   i3, and no active backups, restores or migrations. Check that the old
   Longhorn PV still uses `Retain`.
2. Stop if instance 1 has taken over. The desired count alone cannot select
   the survivor. Review an admission dry run and the Argo CD comparison.
   The only intended change is `spec.instances` from two to one.
   Selectively sync only `postgresql.cnpg.io:Cluster:watchtower-postgres`
   with pruning disabled. Avoid other syncs until validation finishes.
3. [CloudNativePG removes the standby PVC](https://github.com/cloudnative-pg/cloudnative-pg/blob/v1.31.0/internal/controller/cluster_scale.go) during scale-in. Confirm a
   single ready instance 2, the same native binding, a healthy write
   endpoint, working application connections and the nightly backup route.
   Inspect the old claim, PV and Longhorn volume separately. Leave retained
   data untouched. Once detached it no longer follows writes.
4. Resume work gradually after verification. Watch disk stalls, operator
   health and available space during catch-up. Check the next scheduled
   backup separately from any manual Job.

The two instances share a single disk. A failure of that disk can lose
both. After scale-in there is no streaming standby. Reverting the instance
count alone cannot recover the old replica. The only static native PV is
reserved for instance 2. For a fresh install or future replica, first
provision storage matching the expected claim name and node.

## Historical migration steps

The following steps document the original transition. Use the manifests
from #164 for empty directory preparation and #167 for the standby. Never
repeat them on a volume containing data.

### Standby rollout in #167

Use the two selective syncs below while scraping and image processing remain
paused. A full application sync also runs the migrator. Check that the only
pending differences are the two resources below and that no prunes are pending.

1. Sync only `networking.k8s.io:NetworkPolicy:watchtower-postgres`. Check
   that the existing operator rule still allows port 8000 and that the same
   port now accepts other Watchtower PostgreSQL pods in this namespace for
   [primary isolation checks](https://cloudnative-pg.io/docs/1.31/failover/#primary-isolation).
   Keep the existing replication rule on TCP 5432.
2. Repeat the pre-copy checks below. Confirm that the primary is
   `watchtower-postgres-1` and that the only instance name is its own.
   Check the webhook, scheduled backup, host capacity and empty reservation.
   Then sync only `postgresql.cnpg.io:Cluster:watchtower-postgres`.
   CloudNativePG creates the claim and streams a physical copy inside Aether.
   The copy continues if the client disconnects.
3. Watch the new PVC binding, pod init containers, primary role, available
   space and I/O pressure. Confirm streaming and replay on instance 2.
   Keep the Longhorn primary and both claims. Plan the switchover separately.
   CloudNativePG can still fail over if a primary becomes unhealthy.

### Initial setup from #164 only, before reserving the volume

Skip this section when the PV already exists. The original preparation
scripts expect the one-instance manifests from #164.

Use the Aether admin context on a Mac with Python 3, kubectl, yq v4 and
talosctl. Keep the repository paths together. Review the [Talos directory
volume](../../talos/patches/watchtower-pg-aether-01.yaml) and the two manual
Python files. Run the preflight from the repository root.

```sh
/opt/homebrew/bin/python3 -B applications/watchtower/manual/prepare_pg_native.py
```

This checks the API, primary, source claim UID binding and retention, node,
operator, backup status, storage and WAL sender capacity. It submits only
dry runs for Talos, the preparation Job, the PV, and the proposed two-instance
configuration. Admission cannot verify actual scheduling or successful replication.
A preflight pass covers staging only.

After reviewing the results, prepare the empty destination once.

```sh
/opt/homebrew/bin/python3 -B applications/watchtower/manual/prepare_pg_native.py --prepare
```

The patch adds a secure directory volume on aether-01 without rebooting.
A temporary kube-system Job uses the pinned Python image without a service
account token. It mounts only `/var/mnt/watchtower-pg` and uses SYS_ADMIN
for project quotas, DAC_OVERRIDE to inspect the private directory, and
CHOWN and FOWNER to set ownership. It creates only the empty `data` child
with project 510170, inheritance, 170 GiB hard limit, owner 26:26 and mode
0700. Kubelet or the operator can adjust the volume root permissions at
first use. No PGDATA files are created during preparation.

If interrupted, check the existing Job before any retry.

```sh
kubectl --context admin@aether -n kube-system get job watchtower-prepare-pg-xfs
kubectl --context admin@aether -n kube-system logs job/watchtower-prepare-pg-xfs
```

The Job expires 15 minutes after completion. For an already prepared, empty
destination, `--verify-only` creates a verification Job with the destination
mounted read-only. It requires the existing Talos mount and does not apply the
patch. Both commands stop on unexpected contents or a partially applied quota.
After staging the PV, inspect it directly instead of rerunning the setup.

### Migration boundaries

1. Confirm the empty destination and merge only the preparation changes.
   Selectively sync just `:PersistentVolume:watchtower-postgres-native-2`.
   Confirm class `local-nvme`, node `aether-01`, the local path, Retain and
   the reservation for `watchtower/watchtower-postgres-2`. Leave PVC creation
   to CloudNativePG. Do not trigger a full Watchtower sync.
2. Before copying, check primary and PV identities again, ensure the next
   instance is still number 2, review actual scheduler capacity and current
   memory and I/O pressure, and verify a fresh independent i3 backup. Review
   its readback log and restore test status. Avoid overlapping the 04:00
   Europe/Amsterdam backups or migrations. A completed backup Job alone
   cannot prove a successful database restore.
3. Review a separate Cluster-only change for two instances, local-nvme,
   unchanged 170Gi, and resizeInUseVolumes false. Leave the existing PVC
   alone. The operator should create its own new PVC and stream the base
   backup and WAL to the standby inside Aether. Check that the existing
   primary remains on Longhorn and the new instance binds the intended PV.
   Follow replication state, WAL retained by slots, free space on both
   volumes and on /var, and node health. Stop progression if the join stalls.
4. Schedule a controlled switchover separately. Quiesce database writers,
   verify recovery has replayed the primary's final flush LSN, ensure the
   replica is ready, then use CloudNativePG promotion. Check the new primary,
   `watchtower-postgres-rw` endpoint, data, application health and the old
   primary's rejoin as standby before resuming normal work. Allow for client
   reconnection. While both instances are healthy, switching back requires
   catching the old one up and promoting it through the operator.
5. Keep two instances through validation. Scale-in can remove the old PVC.
   A retained PV is no substitute for an up-to-date standby. Review backup,
   data integrity and rollback before any separate scale-down or cleanup.
   One static PV supports only this exact local instance. Prepare another
   PV and sufficient space before any future replacement or scale-out.

The local volume and Longhorn source share the same physical NVMe and XFS
filesystem. Both depend on Talos EPHEMERAL. A disk loss or reset can destroy
both. Project quotas cap usage without reserving space. The staging estimate
uses the current source filesystem usage plus 24 GiB of copy and growth
allowance and leaves 25% of /var free. Recheck before copying and monitor
during migration. Sparse files, WAL and unrelated writes can exceed the
estimate. No second dump is stored on the Ryzen or downloaded to the Mac.

See [static provisioning](https://cloudnative-pg.io/docs/1.31/storage/#static-provisioning-of-persistent-volumes),
[streaming replication](https://cloudnative-pg.io/docs/1.31/replication/) and
[controlled promotion](https://cloudnative-pg.io/docs/1.31/kubectl-plugin/#promote).
