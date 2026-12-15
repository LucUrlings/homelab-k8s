# Aether · Kubernetes homelab

Aether runs Kubernetes on a single Talos Linux mini PC. The plan is to grow to three control-plane nodes and keep most apps at one instance each. The goal is to make the cluster easy to rebuild from Git and add redundancy where downtime matters.

## What's running

- **GitOps** — Argo CD syncs [the cluster manifests](clusters/aether/) from `main`. Renovate proposes updates by pull request. Tuppr applies Talos and Kubernetes upgrades.
- **Networking** — Cilium replaces kube-proxy and enforces network policies. Hubble shows how traffic flows between workloads.
- **HTTPS** — Envoy Gateway provides a shared entry point through the Kubernetes Gateway API. cert-manager uses Cloudflare DNS to obtain a Let's Encrypt wildcard certificate.
- **Secrets** — External Secrets Operator syncs credentials from 1Password into Kubernetes Secrets.

## Current storage

Most workloads can use the NVMe drive in the machine they run on. For apps like Jellyfin, we want the option to restart a single instance on another node and bring its configuration with it.

| Storage class | When to use it |
| --- | --- |
| [OpenEBS LocalPV Hostpath](clusters/aether/openebs.yaml) · `openebs-hostpath` | Default for node-local data. XFS quotas enforce each volume's size limit on the shared NVMe drive. |
| [Longhorn](clusters/aether/longhorn.yaml) · `longhorn` | Opt in for app configuration that should follow a workload between nodes. Volumes currently have one replica. |

The [CloudNativePG operator](clusters/aether/cloudnative-pg.yaml) is installed. The [Docker migration plan](docs/migration.md) proposes moving NVMe storage to Longhorn and letting PostgreSQL handle database replication. Movies and TV shows will live on a separate 22 TB HDD without replication.

## What's next

- Add Metrics Server for live CPU and memory usage in K9s.
- Add a second node, increase selected Longhorn volumes to two replicas and test recovery.
- Back up application data and PostgreSQL to Backblaze B2 and test restores.
- Set up Tinyauth with Google sign-in, monitoring and alerts before migrating Docker apps.

[Architecture decisions](docs/architecture-decisions.md) · [Bootstrap](docs/bootstrap.md) · [Disaster recovery](docs/disaster-recovery.md)
