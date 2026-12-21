#!/usr/bin/env bash
# Run after the NFS service is ready. Check NFS writes and imports on the Ryzen, then verify the NUC can also mount the share.
set -euo pipefail

server=$(kubectl -n nfs get service nfs -o jsonpath='{.spec.clusterIP}')
[[ "$server" == 10.96.0.49 ]] || { echo "Check the NFS Service address first." >&2; exit 1; }
kubectl -n nfs rollout status deployment/nfs --timeout=2m

id="nfs-test-$(date +%s)-$RANDOM"
downloader="$id-downloader"
writer="$id-writer"
reader="$id-reader"
created=()
marker=no

cleanup() {
  if [[ "$marker" == yes ]]; then
    kubectl -n nfs exec "$writer" -- sh -ec '
      for path in "/data/usenet/incomplete/.$1" "/data/usenet/complete/.$1" "/data/media/movies/.$1"; do
        if test -f "$path" && test "$(cat "$path")" = "$1"; then
          rm "$path"
        fi
      done
    ' sh "$id" || echo "Check the share for the test marker .$id" >&2
  fi
  if (( ${#created[@]} )); then
    kubectl -n nfs delete pod "${created[@]}" --ignore-not-found --wait=false
  fi
}
trap cleanup EXIT

client() {
  local name=$1 node=$2 export_path=$3 readonly_mount=$4
  kubectl -n nfs create -f - <<YAML
apiVersion: v1
kind: Pod
metadata:
  name: $name
spec:
  restartPolicy: Never
  activeDeadlineSeconds: 300
  automountServiceAccountToken: false
  nodeSelector:
    kubernetes.io/hostname: $node
  securityContext:
    runAsNonRoot: true
    runAsUser: 1000
    runAsGroup: 1000
    seccompProfile:
      type: RuntimeDefault
  containers:
    - name: test
      image: busybox:1.37
      command: ["sleep", "300"]
      securityContext:
        allowPrivilegeEscalation: false
        readOnlyRootFilesystem: true
        capabilities:
          drop: ["ALL"]
      volumeMounts:
        - name: library
          mountPath: /data
          readOnly: $readonly_mount
  volumes:
    - name: library
      nfs:
        server: $server
        path: $export_path
        readOnly: $readonly_mount
YAML
  created+=("$name")
}

client "$downloader" aether-01 /library/usenet false
client "$writer" aether-01 /library false
client "$reader" aether-02 /library/media true
kubectl -n nfs wait --for=condition=Ready "pod/$downloader" "pod/$writer" "pod/$reader" --timeout=150s || {
  kubectl -n nfs describe pod "$downloader" "$writer" "$reader"
  exit 1
}

marker=yes
kubectl -n nfs exec "$downloader" -- sh -ec '
  grep -q " /data nfs4 rw,.*vers=4[.]1," /proc/mounts
  set -C
  cd /data
  src="incomplete/.$1"
  dst="complete/.$1"
  test ! -e "$dst"
  echo "$1" > "$src"
  before=$(stat -c %i "$src")
  mv "$src" "$dst"
  test "$(stat -c %i "$dst")" = "$before"
' sh "$id"

kubectl -n nfs exec "$writer" -- sh -ec '
  grep -q " /data nfs4 rw,.*vers=4[.]1," /proc/mounts
  set -C
  cd /data
  src="usenet/complete/.$1"
  dst="media/movies/.$1"
  test ! -e "$dst"
  test "$(cat "$src")" = "$1"
  before=$(stat -c %i "$src")
  mv "$src" "$dst"
  test "$(stat -c %i "$dst")" = "$before"
' sh "$id"

kubectl -n nfs exec "$reader" -- sh -ec '
  test "$(cat "/data/movies/.$1")" = "$1"
  grep -q " /data nfs4 ro,.*vers=4[.]1," /proc/mounts
' sh "$id"

kubectl -n nfs exec "$writer" -- sh -ec '
  path="/data/media/movies/.$1"
  test "$(cat "$path")" = "$1" && rm "$path"
' sh "$id"
marker=no
echo "Verified HDD downloads, Ryzen import and read-only NFS access from the NUC."
