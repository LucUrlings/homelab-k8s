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
