#!/usr/bin/env bash
# One-time Aether cutover, from the repository root. Never merge before private testing.
set -euo pipefail

apps=(sabnzbd prowlarr sonarr radarr)
ctx=$(kubectl config current-context)
k() { kubectl --context="$ctx" "$@"; }
[[ "$(k config view --minify -o jsonpath='{.clusters[0].cluster.server}')" == https://api.aether.lucurlings.nl:6443 ]] ||
  { echo "Select Aether first." >&2; exit 1; }

# Only the internal media services and cluster DNS are needed for testing.
# SABnzbd has no outbound dependencies until the operator explicitly releases it.
hold() {
  local app=$1
  {
    cat <<YAML
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: media-restore-hold
  namespace: $app
spec:
  podSelector: {}
  policyTypes: [Egress]
YAML
    if [[ "$app" != sabnzbd ]]; then
      cat <<'YAML'
  egress:
    - to:
        - namespaceSelector:
            matchLabels:
              kubernetes.io/metadata.name: kube-system
          podSelector:
            matchLabels:
              k8s-app: kube-dns
      ports:
        - {protocol: UDP, port: 53}
        - {protocol: TCP, port: 53}
    - to:
        - namespaceSelector:
            matchExpressions:
              - key: kubernetes.io/metadata.name
                operator: In
                values: [sonarr, radarr, prowlarr, sabnzbd, jellyfin]
      ports:
        - {protocol: TCP, port: 8989}
        - {protocol: TCP, port: 7878}
        - {protocol: TCP, port: 9696}
        - {protocol: TCP, port: 8080}
        - {protocol: TCP, port: 8096}
YAML
    fi
  } | k create -f -
}

prepare_storage() {
  k wait --for=condition=Ready node/aether-02 --timeout=2m
  for app in "${apps[@]}"; do
    existing=$(k get ns "$app" --ignore-not-found -o name)
    [[ -z "$existing" ]] || { echo "Review existing namespace $app first."; exit 1; }
    # Stop on retained volumes from either generation of the library.
    existing=$(k get pv "$app-library" "$app-library-local" --ignore-not-found -o name)
    [[ -z "$existing" ]] || { echo "Review existing $existing first."; exit 1; }
  done
  for app in "${apps[@]}"; do
    dir=applications/$app
    k create namespace "$app"
    k label namespace "$app" pod-security.kubernetes.io/enforce=baseline
    hold "$app"
    k create -f "$dir/network-policy.yaml" -f "$dir/service.yaml" -f "$dir/config.yaml"
    if [[ "$app" != prowlarr ]]; then k create -f "$dir/library.yaml"; fi
    k -n "$app" wait --for=jsonpath='{.status.phase}'=Bound pvc --all --timeout=3m
  done
}

pause_sab() {
  # Pass the key only on the process's stdin, with no redirects.
  k -n sabnzbd exec deploy/sabnzbd -- s6-setuidgid abc sh -ec '
    key=$(sed -nE "s/^ *api_key *= *([[:alnum:]]+) *$/apikey=\\1/p" /config/sabnzbd.ini)
    test -n "$key"
    printf "%s" "$key" | curl -q -fs --noproxy "*" --max-time 10 -G --data @- \
      "http://127.0.0.1:8080/api?mode=pause&output=json"
  ' | jq -e '.status == true' >/dev/null
}

start_private() {
  for app in "${apps[@]}"; do
    # Another policy could allow egress or Envoy traffic. Start only with our two policies.
    k -n "$app" get networkpolicies -o json | jq -e --arg app "$app" '
      (.items | length) == 2 and
      any(.items[]; .metadata.name == $app and .spec.policyTypes == ["Ingress"]) and
      any(.items[]; .metadata.name == "media-restore-hold" and .spec.policyTypes == ["Egress"] and
        .spec.podSelector == {} and ($app != "sabnzbd" or (.spec.egress // []) == []))' >/dev/null
    existing=$(k -n "$app" get deploy "$app" --ignore-not-found -o name)
    if [[ -z "$existing" ]]; then k create -f "applications/$app/deployment.yaml"; fi
    k -n "$app" rollout status "deploy/$app" --timeout=6m
    if [[ "$app" == sabnzbd ]]; then
      for attempt in {1..15}; do
        if pause_sab; then break; fi
        if [[ "$attempt" == 15 ]]; then echo "Could not pause SABnzbd. Egress remains blocked."; exit 1; fi
        sleep 2
      done
      echo "SABnzbd paused. Outbound traffic remains blocked."
      # Ensure all three category folders exist before the importers start.
      k -n sabnzbd exec deploy/sabnzbd -c sabnzbd -- s6-setuidgid abc sh -ec '
        grep -Eq " /library/usenet /data/usenet rw(,| ).*- xfs [^ ]+ rw(,|$)" /proc/self/mountinfo
        cd /data/usenet/complete
        umask 007
        mkdir -p movies tv prowlarr
      '
    fi
  done
  bash infrastructure/tests/media.sh
}

prepare_clients() {
  bash infrastructure/tests/media.sh
  local chart=infrastructure/configs/dashboard-access
  helm lint "$chart"
  for app in "${apps[@]}"; do
    item="aether-$app-oidc"
    count=$(op item list --vault Aether --format json | jq --arg title "$item" '[.[] | select(.title==$title)] | length')
    if [[ "$count" == 0 ]]; then
      op item create --vault Aether --category Login --title "$item" \
        "username=aether-$app" --generate-password=64,letters,digits >/dev/null
      echo "Created $item in Aether"
    else
      [[ "$count" == 1 && "$(op read "op://Aether/$item/username")" == "aether-$app" ]] ||
        { echo "Check $item in Aether before proceeding."; exit 1; }
    fi
    # Pre-create only these four references so Authentik can mount the new secrets on rollout.
    helm template dashboard-access "$chart" -n authentik --show-only templates/credentials.yaml |
      yq "select(.metadata.name == \"$item\")" |
      k apply --server-side --field-manager=media-restore -f -
    k -n authentik wait --for=condition=Ready "externalsecret/$item" --timeout=3m
  done
  echo "Credentials synced. No routes published."
}

case "${1:-}" in
  storage) prepare_storage ;;
  private) start_private ;;
  clients) prepare_clients ;;
  *) echo "Use storage, private or clients. See docs/media.md."; exit 2 ;;
esac
