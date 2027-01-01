# Devstation

[The Argo CD application](../../clusters/aether/agent-devstation.yaml) combines
the upstream chart with Aether's storage and ingress policies. Keep the chart
commit and the image digest from the same successful upstream build. Sync
manually to control when the single workspace restarts. Devstation runs only
on the Ryzen node (`aether-01`). No Kubernetes token is mounted.

## Native storage on the Ryzen

The chart mounts `agent-devstation-home-native` at `/home/dev` and
`agent-devstation-workspaces-native` at `/home/dev/workspaces`. These
[prebound local volumes](native-storage.yaml) use the non-default
`local-nvme` class, node affinity to `aether-01` and the Retain policy.
Both volumes depend on one SSD. The editor is unavailable when the node
is down. Keep independent backups of credentials, editor state and
unpushed work.

The [Talos directory patch](../../talos/patches/devstation-aether-01.yaml)
uses the existing XFS filesystem on the Ryzen NVMe. Apply it only on
`aether-01`. Directory volumes share space with the rest of `/var` and are
lost if EPHEMERAL is wiped. The XFS limits cap usage without reserving space.

| Volume | Directory | Project | Hard limit | UID and GID |
| --- | --- | --- | --- | --- |
| Home | `/var/mnt/devstation/home` | 510020 | 20 GiB | 1000 and 1000 |
| Workspaces | `/var/mnt/devstation/workspaces` | 510030 | 30 GiB | 0 and 1000 |

Toolchains need executable files. Talos [directory volumes](https://docs.siderolabs.com/talos/v1.15/configure-your-talos-cluster/storage-and-disk-management/disk-management/user#volumetype-directory)
default to `noexec`. The patch sets `secure: false` on this one bind mount,
which also clears `nodev` and `nosuid` there. Keep `nosuid,nodev` on both PVs.

### Verify host and container mounts separately

On this cluster, the kubelet's XFS mounts on the host show
`rw,nosuid,nodev`. Inside the container, both the original Longhorn mounts
and the native mounts showed `rw,relatime`. The API stripped
`bindMountOptions` during a server dry run. The host flags apply only to
the host mounts. Device access and set-ID execution inside the editor
need separate checks.

Check the rendered Deployment and the running editor pod. Require
`allowPrivilegeEscalation: false`, the `RuntimeDefault` seccomp profile
and a drop of `ALL` capabilities with only `CHOWN`, `DAC_OVERRIDE`,
`FOWNER`, `KILL`, `SETGID` and `SETUID` added back. Reject `MKNOD` and
`SYS_ADMIN`. Verify `NoNewPrivs` is 1 in the running editor container.
Recheck these settings and both mount views after chart or runtime changes.

### Preparation for an existing Longhorn deployment

The helper below is for the original migration only. It requires a running
editor on the two original Longhorn claims and no native PVs or PVCs yet.
Finish preparation before syncing the native manifests. Do not rerun
these commands on populated storage or after the switch.

From the repo root, use the local Aether configs under `~/.talos/aether`.
The first command runs checks and server dry runs. The second runs the same
checks, adds the directory with `--mode=no-reboot` and submits one short-lived
Job in `kube-system`. Only the new directory is mounted. The Job uses
`SYS_ADMIN` for XFS project quotas and has no service account token.

```sh
python3 applications/agent-devstation/manual/prepare_native.py
python3 applications/agent-devstation/manual/prepare_native.py --prepare
```

If the connection drops, inspect the existing Job before trying again.
It expires 15 minutes after finishing. A repeat run only verifies fully
prepared, empty directories. Inspect any partial setup manually.

```sh
kubectl --context admin@aether -n kube-system get job devstation-prepare-xfs
kubectl --context admin@aether -n kube-system logs job/devstation-prepare-xfs
```

To check existing targets, run the following from the repo root. This
creates a separate verification Job with the directory mounted read-only.
It never applies a Talos patch. The Job prints XFS limits, charged inodes
and the capacity reported for each directory. It allows up to ten seconds
for XFS to release the inode of the deleted inheritance probe. A persistent
mismatch fails verification. Leave both directories intact for inspection.

```sh
python3 applications/agent-devstation/manual/prepare_native.py --verify-only
```

### Cutover and rollback

1. With the editor on Longhorn and the API and Argo CD stable, sync only
   the five resources in `native-storage.yaml`. Mount the empty PVCs in an
   isolated pod as UID/GID 1000 with no capabilities. While mounted,
   verify `rw,nosuid,nodev` on both kubelet mounts on the host. In the
   pod, check both XFS paths, quotas, project inheritance, writing and
   direct execution. Remove only the test files.
2. Stop the editor and wait for every writer to exit. Make an encrypted
   backup off the node and verify the checksum of the decrypted stream.
   Mount the original claims read-only. Copy home and workspaces as two
   separate trees because workspaces is nested under home in the editor.
   Reject device nodes, FIFOs, file capabilities (`security.capability`)
   and other unsupported special files. Skip transient Unix sockets.
   Verify file hashes, links, ownership, permissions and extended
   attributes. Leave the editor stopped if any check fails.
3. Merge only after verification. Wait for Argo CD to render both native
   claims. Check the Deployment settings above and review the diff for
   unrelated changes. Verify both copies again while writers are stopped.
   Manually sync only the Devstation Deployment without pruning.
4. Confirm both XFS paths in the running editor, inspect the host mounts
   and check the container settings above. Test the editor before
   resuming work.

The [original Longhorn claims](storage.yaml) remain declared for rollback.
They hold the data as of the offline copy. If the editor has written to
native storage, stop it and back up and reconcile those writes first.
Revert both Helm claim names together, review the Deployment diff and
manually sync only that Deployment. Keep both pairs of claims intact.

## Monitoring

The chart provides a PodMonitor, alert rules and a seven-panel dashboard.
Grafana watches dashboard ConfigMaps in `monitoring` and `agent-devstation`
using [namespace-scoped access](../../clusters/aether/grafana-dashboards.yaml).
After syncing the dashboard ConfigMap, open **DevStation** in Grafana and
select **Prometheus**. If the panels are empty, check that
`up{namespace="agent-devstation",devstation_release="agent-devstation"}`
returns 1 in Prometheus. The scrape endpoint stays off the editor Service.

## Browser access

Use [code.lucurlings.nl](https://code.lucurlings.nl/). The
[dashboard chart](../../infrastructure/configs/dashboard-access/README.md)
configures the `aether-code` client and checks `Devstation Admins` in
Authentik and Envoy. Give only the workspace owner direct membership.
Every admitted user controls the same terminal, files and credentials.

Proxy mode disables code-server's password. Keep the Service internal and
the namespace free of additional ingress rules. Allow only the Envoy proxy
pods on 8080 and Prometheus on 9090. Do not add a direct route. Kubernetes
users with exec or port-forward permissions can bypass browser login.

## First deployment

On a fresh node, provision and verify the Talos directory, both XFS
projects and their hard limits before starting the editor. The migration
helper requires a running Longhorn deployment. A fresh install needs
separate host preparation. Argo CD cannot create the directories or set
quotas. Sync the five native resources separately and test the empty mounts
as above. A full app sync also creates the two legacy claims, which hold
no previous data on a fresh install.

1. Before merging, create the dedicated namespace, enforce the baseline
   pod security standard and apply [network-policy.yaml](network-policy.yaml).
   Render the pinned chart with the application's Helm values and apply only
   its ClusterIP Service. This lets Envoy resolve the backend while the
   editor is stopped. The dashboard chart creates the ReferenceGrant.
2. Prepare the `aether-code-oidc` Login in the Aether vault with username
   `aether-code` and a generated password. Apply just its rendered ExternalSecret
   in `authentik` and wait for Ready before the worker mounts it.
3. After the dashboard and worker sync, confirm the provider is available,
   the `dashboard-code` policy is accepted and the route references resolve.
   Check that signed-out access redirects to Authentik and a regular account
   is denied. Add only the owner to the group. The owner may get a 503 until
   the first sync because the Service has no ready endpoints.
4. After native storage passes verification, sync the app. Wait for the pod
   to become ready and the route references to resolve. Recheck access in
   fresh browser sessions. As the owner, open a terminal and reload the page
   to verify WebSockets and single sign-on. Check the Prometheus target.

If access checks fail, keep the deployment stopped. To take a running
workspace offline, scale its deployment to zero and retain all claims.

## Update proposals

The [update workflow](../../.github/workflows/devstation-update.yml) checks
upstream every six hours. Manual runs default to a dry run. For PR creation
enable **Allow GitHub Actions to create and approve pull requests** in
[Actions settings](https://github.com/LucUrlings/homelab-k8s/settings/actions).
The workflow only proposes changes. Review the upstream chart and its CPU
and memory defaults, merge the PR yourself, then sync Devstation manually.

Aether follows signed builds from `main`. Keep the Git chart revision and
image digest together. [Devstation #40](https://github.com/Sublevate/agent-devstation/pull/40)
publishes an OCI chart on full releases. Aether ignores those release tags
and keeps using the chart from each verified nightly commit.

The [verifier](../../infrastructure/updates/devstation.py) checks the latest
successful main run of `publish-nightly.yml` and its manifest and signing jobs.
It resolves `nightly-<full SHA>` to an OCI index and verifies its digest
with Cosign against the exact GitHub workflow, branch, issuer and commit.
The signed publication number and both Linux image configs must match the
run. A rebuild can change just the digest. A failed run cannot supply a
new pin, even if it replaced the same commit's tag.

From the repo root, with Python 3.9+, mikefarah/yq v4, curl and Cosign v3
installed, run the offline tests and preview the live diff.

```sh
python3 -B -m unittest discover -s infrastructure/updates -v
python3 infrastructure/updates/devstation.py
```

[Renovate](../../renovate.json) handles the other app image pins, including
Watchtower's PostgreSQL image and the media restore helper. These are
registry updates without Devstation's publisher-specific verification.
The bot needs package read access for private images such as Watchtower.
Existing Argo CD sync policies still apply after merge.
