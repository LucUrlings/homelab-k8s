# Aether · Kubernetes homelab

Aether runs Kubernetes on a single Talos Linux mini PC. The plan is to grow to three control-plane nodes and keep most apps at one instance each. The goal is to make the cluster easy to rebuild from Git and add redundancy where downtime matters.

## What's running

- **GitOps** — Argo CD syncs [the cluster manifests](clusters/aether/) from `main`. Renovate proposes updates by pull request. Tuppr applies Talos and Kubernetes upgrades.
- **Networking** — Cilium replaces kube-proxy and enforces network policies. Hubble shows how traffic flows between workloads.
- **HTTPS** — Envoy Gateway provides a shared entry point through the Kubernetes Gateway API. cert-manager uses Cloudflare DNS to obtain a Let's Encrypt wildcard certificate.
- **Sign-in** — [Authentik](clusters/aether/authentik.yaml) uses [Git-managed blueprints](infrastructure/configs/dashboard-access/README.md) for all six dashboards. Grafana and [Argo CD](https://argocd.lucurlings.nl) handle OIDC directly. Envoy handles it for Longhorn, Hubble, Prometheus and Alertmanager. See the [access policy](docs/architecture-decisions.md#007--reverse-proxy-and-authentication).
- **Secrets** — External Secrets Operator syncs credentials from 1Password into Kubernetes Secrets.

## Current storage

Longhorn provides two storage classes for NVMe data. Both retain volumes when a claim is deleted.

| Storage class | When to use it |
| --- | --- |
| [`longhorn-local`](clusters/aether/longhorn-local.yaml) | Default for node-local data. A single replica stays on the workload's node. Losing that node makes the volume unavailable. |
| [`longhorn`](clusters/aether/longhorn.yaml) | Choose this for app state such as Jellyfin configuration. Start with one replica and add a second on another node once available. |

The [CloudNativePG operator](clusters/aether/cloudnative-pg.yaml) is installed. The [Docker migration plan](docs/migration.md) uses local storage for each PostgreSQL instance so PostgreSQL handles replication. Movies and TV shows will stay on a separate 22 TB HDD without replication.

## What's next

- Add Metrics Server for live CPU and memory usage in K9s.
- Add a second node, increase selected Longhorn volumes to two replicas and test recovery.
- Back up application data and PostgreSQL to Backblaze B2 and test restores.
- Configure alert notifications.

[Architecture decisions](docs/architecture-decisions.md) · [Bootstrap](docs/bootstrap.md) · [Disaster recovery](docs/disaster-recovery.md)
