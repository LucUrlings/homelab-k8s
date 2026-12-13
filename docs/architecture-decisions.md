# Aether architecture decisions

## 001 · GitOps and upgrades

Accepted on 13 December 2026.

Use Argo CD to sync Kubernetes resources from Git and provide a graphical view of application health and changes. Use [Tuppr](https://github.com/home-operations/tuppr) to apply Talos and Kubernetes upgrades declared in Git.

Review the target version and supported upgrade path before merging. Talos upgrades reboot the node, so plan for downtime while Aether has one node. As the cluster grows, upgrade one node at a time and verify health before proceeding.

Restrict access to Tuppr's namespace because it needs Talos administrator privileges. Keep independent access to the Talos API for recovery when Argo CD or Tuppr is unavailable.
