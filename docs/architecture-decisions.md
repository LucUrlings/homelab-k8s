# Aether architecture decisions

## 001 · GitOps and upgrades

Accepted on 13 December 2026.

Use Argo CD to sync Kubernetes resources from Git and provide a graphical view of application health and changes. Use [Tuppr](https://github.com/home-operations/tuppr) to apply Talos and Kubernetes upgrades declared in Git.

Review the target version and supported upgrade path before merging. Talos upgrades reboot the node, so plan for downtime while Aether has one node. As the cluster grows, upgrade one node at a time and verify health before proceeding.

Restrict access to Tuppr's namespace because it needs Talos administrator privileges. Keep independent access to the Talos API for recovery when Argo CD or Tuppr is unavailable.

## 002 · Operating system

Accepted on 13 December 2026.

Use Talos Linux with Secure Boot enabled. Manage nodes remotely
through talosctl, with declarative machine configuration patches
stored in Git.

Store complete machine configurations and recovery credentials
in the Aether Infrastructure vault in 1Password.

## 003 · Secrets management

Accepted on 13 December 2026.

Use External Secrets Operator with the 1Password SDK provider.

Maintain two separate vaults:

- Aether — application credentials and API tokens.
- Aether Infrastructure — administrative credentials, encryption
  keys and cluster recovery material.

Grant the cluster read-only access to the Aether vault.
Synchronize secrets every 12 hours and retain existing Kubernetes
secrets during provider outages.

## 004 · Recovery

Rebuild Kubernetes from Git and 1Password. Retire scheduled and
pre-upgrade etcd snapshots. Keep the existing B2 lifecycle rules
and decryption key until the last snapshot expires.

Aether currently has one control plane. Plan for three schedulable
control-plane nodes when all three machines are available. Losing one
member then leaves a quorum. Back up application data independently
and test recovery before relying on a stateful service.

## 005 · Dependency management

Accepted on 14 December 2026.

Use Renovate to propose dependency updates through pull requests.
Require manual approval before merging.

Use Argo CD automatic synchronization and self-healing.
Keep automatic pruning disabled.

## 006 · Cluster networking

Accepted on 14 December 2026.

Use Cilium as the cluster CNI with full kube-proxy replacement,
Kubernetes IPAM and VXLAN tunnelling.

Use Hubble Relay and Hubble UI for network observability.

Use Cilium LB IPAM and L2 announcements for exposing services
on the local network once address pools are configured.

Implement workload isolation through default-deny network
policies and explicit access rules.

## 007 · Reverse proxy and authentication

Updated on 16 December 2026.

Use standalone Envoy Gateway with Kubernetes Gateway API.
Keep Cilium's built-in Gateway API controller disabled.

Use Authentik for browser sign-in. Prefer native OIDC and use Envoy
Gateway OIDC for apps without it. Redirect directly to Authentik and
disable local passwords where practical. Keep recovery credentials
in 1Password and document how to restore local access.

Reserve `authentik Admins` for Authentik. Each backend requires its own
admin group for browser access. Keep media viewer access, library access
and administrator privileges independent. Check API, mobile and TV clients before
requiring browser redirects.

For Grafana recovery, revert the SSO-only settings in Git so Argo CD
restores the login form and basic authentication. Use the local admin
credentials from 1Password.

Envoy terminates HTTPS with the wildcard certificate and forwards HTTP
to Argo CD on port 80. For recovery, remove the public HTTPRoute from Git
and the cluster before enabling local login. Disable the account before
restoring the route.

Use WireGuard for private remote access.

## 008 · Bootstrap

Install Cilium and Argo CD with Helm and apply the Talos access
policy before enabling GitOps. The root manages child applications.
Each retries independently while operators install their CRDs.
After retries run out, resolve the error and sync the affected app.

## 009 · Workload placement and shared media

Let Kubernetes place application pods on any eligible node by default.
Use a hard node selector only when a workload needs hardware attached to
that node. Document the dependency wherever the selector is defined.

Jellyfin runs on `aether-02` for the attached HDD and Intel Quick Sync.
It reads `/var/mnt/storage/library/media` through a read-only local PV.
Its temporary transcodes stay on the NUC SSD.

SABnzbd, Sonarr and Radarr also run on `aether-02`. SABnzbd has direct
access to the download tree. Each importer mounts the whole library once
so a move from completed downloads to media can use a filesystem rename.
Partial and completed downloads stay on the HDD. The apps keep their
databases and configuration on separate replicated Longhorn volumes.

Prowlarr and request services can use the internal APIs from either node.
If the NUC or its disk is unavailable, the disk-dependent apps must wait
for recovery. See the [media guide](media.md) for mount checks.
