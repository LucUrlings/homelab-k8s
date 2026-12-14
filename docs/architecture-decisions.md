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

## 004 · Cluster backups

Accepted on 13 December 2026.

Store encrypted etcd snapshots in Backblaze B2 using its
S3-compatible API.

Encrypt snapshots before upload using post-quantum age encryption.
Keep the private decryption key outside the cluster.

| Schedule | Time (UTC) |
| --- | --- |
| Daily | 03:00 |
| Weekly | Sunday 03:15 |
| Monthly | First day 03:30 |
| Pre-upgrade | Argo CD PreSync hook |

Manage retention through Backblaze lifecycle rules.
Retain monthly snapshots for two years.

Use a dedicated write-only application key restricted to the
etcd/ prefix.

Application data requires independent backups.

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

Accepted on 14 December 2026. Implementation pending.

Use standalone Envoy Gateway with Kubernetes Gateway API.
Keep Cilium's built-in Gateway API controller disabled.

Use Tinyauth for forward authentication and Google sign-in,
subject to successful integration testing.

Use WireGuard for private remote access.

## 008 · Bootstrap ordering

Accepted on 14 December 2026.

Bootstrap Cilium and Argo CD manually through Helm.
Transfer management to Argo CD after installation.

Use sync waves and custom Application health checks to deploy
infrastructure in dependency order.

Keep bootstrap credentials outside Git.
