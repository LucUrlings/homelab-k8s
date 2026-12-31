# Devstation

[The Argo CD application](../../clusters/aether/agent-devstation.yaml) combines
the upstream chart with Aether's storage and ingress policies. Keep the chart
commit and the image digest from the same successful upstream build. Sync
manually to control when the single workspace restarts. Devstation runs only
on the Ryzen node (`aether-01`). No Kubernetes token is mounted.

Both claims use [longhorn-local](../../clusters/aether/longhorn-local.yaml).
Each has one replica on the Ryzen SSD. The home claim holds 20 GiB at
`/home/dev` and the workspace claim holds 30 GiB at `/home/dev/workspaces`.
The editor is unavailable while the node is down. Keep independent backups
of credentials, editor state and unpushed work in case the SSD fails.

## Prepare native storage on the Ryzen

The editor keeps using both `-local` claims during preparation.
[Native storage](native-storage.yaml) adds two empty, prebound `-native`
claims and a non-default static StorageClass. Both PVs have node affinity
to `aether-01` and use Retain. Neither the old claims nor Helm values change.

The [Talos directory patch](../../talos/patches/devstation-aether-01.yaml)
uses the existing XFS filesystem on the Ryzen NVMe. Apply it only on
`aether-01` through the helper below. Directory volumes share space with
the rest of `/var` and are lost if EPHEMERAL is wiped. Keep independent
backups. The XFS limits cap usage without reserving space.

| Volume | Directory | Project | Hard limit | UID and GID |
| --- | --- | --- | --- | --- |
| Home | `/var/mnt/devstation/home` | 510020 | 20 GiB | 1000 and 1000 |
| Workspaces | `/var/mnt/devstation/workspaces` | 510030 | 30 GiB | 0 and 1000 |

Toolchains need executable files. Talos [directory volumes](https://docs.siderolabs.com/talos/v1.15/configure-your-talos-cluster/storage-and-disk-management/disk-management/user#volumetype-directory)
default to `noexec`. The patch sets `secure: false` on this one bind mount,
which also clears `nodev` and `nosuid` there. Both PVs request those two
restrictions again for the workload.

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

After review and merge, wait for a stable API and Argo CD controller.
Sync only the five new storage resources. Before scheduling downtime,
test both PVCs in an isolated pod as UID/GID 1000. Verify the limits,
`nosuid,nodev`, file creation and execution. Keep the editor on Longhorn
until that passes and an independent backup is verified.

For a later cutover, stop the editor, wait for all writers to exit and copy
each volume separately. The workspace mount is nested under home. Verify
contents and metadata before changing either Helm claim. Keep both original
volumes for rollback and account for any writes made after switching back.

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
4. Sync `agent-devstation` in Argo CD. Wait for both claims to bind, the pod
   to become ready and the route references to resolve. Recheck access in
   fresh browser sessions. As the owner, open a terminal and reload the page
   to verify WebSockets and single sign-on. Check the Prometheus target.

If access checks fail, keep the deployment stopped. To take a running
workspace offline, scale its deployment to zero and keep both claims.

## Update proposals

The [update workflow](../../.github/workflows/devstation-update.yml) checks
upstream every six hours. Manual runs default to a dry run. For PR creation
enable **Allow GitHub Actions to create and approve pull requests** in
[Actions settings](https://github.com/LucUrlings/homelab-k8s/settings/actions).
The workflow only proposes changes. Review the upstream chart and its CPU
and memory defaults, merge the PR yourself, then sync Devstation manually.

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
