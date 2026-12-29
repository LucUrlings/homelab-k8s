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

The `-local` claims start empty and bind when the scheduler places the pod.
When replacing an empty installation, sync the new claims and Deployment
together. Keep the previous claims until the editor is ready and each new
volume has one healthy replica on `aether-01`. The Retain reclaim policy
keeps the backing volumes after claim deletion.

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
