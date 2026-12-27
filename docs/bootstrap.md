# Bootstrapping Aether

This guide creates a fresh Kubernetes cluster using the existing
Aether cluster identity.

See [Disaster recovery](disaster-recovery.md) for restoring application data.

## 1. Prerequisites

Install the required command-line tools on macOS.

```bash
brew install talosctl kubectl helm yq jq age \
  cilium-cli hubble argocd 1password-cli
```

Clone the repository and run the following commands from its root.

```bash
git clone git@github.com:LucUrlings/homelab-k8s.git
cd homelab-k8s
```

## 2. Retrieve infrastructure credentials

Sign in to 1Password and retrieve the recovery documents.

```bash
umask 077
mkdir -p ~/.talos/aether

for file in secrets.yaml aether-01.yaml talosconfig kubeconfig; do
  op document get "Aether - $file" \
    --vault "Aether Infrastructure" \
    --out-file "$HOME/.talos/aether/$file"
done

export TALOSCONFIG="$HOME/.talos/aether/talosconfig"
export KUBECONFIG="$HOME/.talos/aether/kubeconfig"
```

## 3. Install Talos

Boot the appropriate Talos Secure Boot installation image.
Ensure the machine is connected through Ethernet.

Set the node address to the address shown on the Talos console.

```bash
export NODE_IP="192.168.2.2"

talosctl get disks --insecure --nodes "$NODE_IP"
talosctl get securitystate --insecure --nodes "$NODE_IP"
```

Verify the installation disk, Secure Boot status and machine
configuration before proceeding. Installation erases the target disk.

Ensure api.aether.lucurlings.nl resolves to the control-plane
address.

```bash
# Replace the access document in older exports to remove backup privileges.
config="$HOME/.talos/aether/aether-01.yaml"
yq -i 'select(.kind == "KubeTalosAPIAccessConfig") = load("talos/patches/api-access.yaml")' "$config"

talosctl validate \
  --config ~/.talos/aether/aether-01.yaml \
  --mode metal

talosctl apply-config \
  --insecure \
  --nodes "$NODE_IP" \
  --file ~/.talos/aether/aether-01.yaml
```

Remove the installation media when installation completes.

## 4. Bootstrap Kubernetes

```bash
talosctl config endpoint "$NODE_IP"
talosctl config node "$NODE_IP"

talosctl service etcd
```

Once etcd reaches Preparing, bootstrap exactly once.

```bash
talosctl bootstrap
```

Wait for the Kubernetes API to become available.

```bash
kubectl get nodes
```

The node is expected to remain NotReady until Cilium is installed.

## 5. Install Cilium

```bash
helm repo add cilium https://helm.cilium.io/
helm repo update cilium

helm install cilium cilium/cilium \
  --version "$(yq '.spec.sources[0].targetRevision' clusters/aether/cilium.yaml)" \
  --namespace kube-system \
  --values infrastructure/configs/cilium/values.yaml
```

Verify networking.

```bash
cilium status --wait
kubectl get nodes
talosctl health
```

## 6. Install Argo CD

```bash
helm repo add argo https://argoproj.github.io/argo-helm
helm repo update argo

helm install argocd argo/argo-cd \
  --version "$(yq '.spec.source.targetRevision' clusters/aether/argocd.yaml)" \
  --namespace argocd \
  --create-namespace \
  --wait --timeout 10m
```

## 7. Restore 1Password integration

Retrieve the read-only service account token from the
Aether Infrastructure vault.

The following commands assume zsh.

```bash
kubectl create namespace external-secrets

read -rs "OP_TOKEN?Paste the 1Password service account token: "

printf '%s' "$OP_TOKEN" |
  kubectl create secret generic onepassword-service-account \
    --namespace external-secrets \
    --from-file=token=/dev/stdin

unset OP_TOKEN
```

## 8. Activate GitOps

Review the upgrade targets in infrastructure/upgrades before
proceeding. Applying the root application enables automated
reconciliation.

```bash
kubectl apply -f infrastructure/configs/talos-access-policy/resources.yaml &&
  kubectl apply -f bootstrap/argocd/root.yaml

kubectl get applications -n argocd -w
```

Wait for all applications to become Synced and Healthy.

## 9. Configure administrator access

Create each application group from the [access chart](../infrastructure/configs/dashboard-access/values.yaml)
in Authentik before switching its access policy. Add the operator directly.
Use standalone groups without parents, children, roles or superuser rights.
Keep kubectl available for recovery. Get fresh tokens after changing groups.

Sign in to [Argo CD](https://argocd.lucurlings.nl) through Authentik with
a member of `Argo CD Admins`. The `argocd-oidc` Login in the Aether vault
holds the client ID and secret. The strict redirect URI is
`https://argocd.lucurlings.nl/auth/callback`.

The following local login steps are only for private recovery after
removing the public route and enabling the built-in admin account.

```bash
kubectl port-forward -n argocd svc/argocd-server 8080:80
```

Open http://localhost:8080. Use the saved administrator password or,
for a fresh install, retrieve the initial password in another terminal.

```bash
argocd admin initial-password -n argocd
```

Change the password, save it in Aether Infrastructure and
verify the new login before deleting the initial secret.

```bash
kubectl delete secret argocd-initial-admin-secret -n argocd --ignore-not-found
```

Disable the local admin account before restoring the public route.

## 10. Verify the cluster

```bash
talosctl health
cilium status
kubectl get nodes
kubectl get applications -n argocd
kubectl get clustersecretstores
kubectl get externalsecrets -n cert-manager
kubectl get talosupgrades,kubernetesupgrades
```

Confirm that all nodes are Ready, applications are healthy,
and the Cloudflare credential is synchronized.
