#!/usr/bin/env bash
# Run after binding the three local claims, before or after changing the deployments.
set -euo pipefail

ctx=$(kubectl config current-context)
k() { kubectl --context="$ctx" "$@"; }
[[ "$(k config view --minify -o jsonpath='{.clusters[0].cluster.server}')" == https://api.aether.lucurlings.nl:6443 ]] ||
  { echo "Select Aether first." >&2; exit 1; }

pod="media-disk-$(date +%s)-$RANDOM-$RANDOM"
created=()
importer=

probe() {
  local app=$1 script=$2
  shift 2
  k -n "$app" exec "$pod" -- sh -ec "$script" sh "$@"
}

cleanup() {
  local app failed=0
  if [[ -n "$importer" ]]; then
    probe "$importer" '
      for path in "/data/usenet/incomplete/.$1" "/data/usenet/complete/$2/.$1" "/data/media/$2/.$1"; do
        if test -f "$path" && test ! -L "$path" && test "$(cat "$path")" = "$1"; then
          rm "$path"
        fi
      done
    ' "$pod" "$category" || { echo "Check the HDD for .$pod" >&2; failed=1; }
  fi
  if (( ${#created[@]} )); then
    for app in "${created[@]}"; do
      k -n "$app" delete pod "$pod" --ignore-not-found --timeout=60s || failed=1
    done
  fi
  if (( failed )); then exit 1; fi
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM

client() {
  local app=$1 suffix=$2 claim=$1-library-local
  echo "Checking $claim on aether-02"
  k -n "$app" get pvc "$claim" -o json | jq -e --arg claim "$claim" '
    .status.phase == "Bound" and .metadata.deletionTimestamp == null and
    .spec.volumeName == $claim and .spec.storageClassName == "" and
    .spec.accessModes == ["ReadWriteOnce"]' >/dev/null
  k get pv "$claim" -o json | jq -e --arg app "$app" --arg path "/var/mnt/storage/library$suffix" '
    .status.phase == "Bound" and .metadata.deletionTimestamp == null and
    .spec.claimRef.name == .metadata.name and .spec.claimRef.namespace == $app and
    .spec.persistentVolumeReclaimPolicy == "Retain" and .spec.local.path == $path and
    (.spec.storageClassName // "") == "" and .spec.accessModes == ["ReadWriteOnce"]' >/dev/null
  k -n "$app" create -f - <<YAML
apiVersion: v1
kind: Pod
metadata:
  name: $pod
spec:
  restartPolicy: Never
  activeDeadlineSeconds: 300
  terminationGracePeriodSeconds: 1
  automountServiceAccountToken: false
  enableServiceLinks: false
  nodeSelector:
    kubernetes.io/hostname: aether-02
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
          mountPath: /data$suffix
  volumes:
    - name: library
      persistentVolumeClaim:
        claimName: $claim
YAML
  created+=("$app")
}

client sabnzbd /usenet
client sonarr ""
client radarr ""
for app in "${created[@]}"; do
  k -n "$app" wait --for=condition=Ready "pod/$pod" --timeout=90s
  probe "$app" '
    case "$1" in
      sabnzbd) suffix=/usenet; dirs="usenet/incomplete usenet/complete usenet/complete/tv usenet/complete/movies usenet/complete/prowlarr" ;;
      sonarr) suffix=; dirs="usenet/complete/tv media/tv" ;;
      radarr) suffix=; dirs="usenet/complete/movies media/movies" ;;
    esac
    grep -Eq " /library$suffix /data$suffix rw(,| ).*- xfs [^ ]+ rw(,|$)" /proc/self/mountinfo || {
      echo "Expected a writable XFS mount of /library$suffix at /data$suffix" >&2
      exit 1
    }
    for dir in $dirs; do
      cd "/data/$dir"
      test -r . && test -w . && test -x . || { echo "$1 cannot access /data/$dir" >&2; exit 1; }
    done
  ' "$app"
done

# One tiny hidden file per importer. Its device and inode must survive both moves.
for importer in sonarr radarr; do
  if [[ "$importer" == sonarr ]]; then category=tv; else category=movies; fi
  echo "Checking SABnzbd -> $importer rename into /data/media/$category"
  inode=$(probe sabnzbd '
    cd /data/usenet
    src="incomplete/.$1"
    dst="complete/$2/.$1"
    set -C
    echo "$1" > "$src"
    stat -c "%d:%i" "$src"
    test ! -e "$dst"
    test ! -L "$dst"
    mv -n "$src" "$dst"
    test ! -e "$src"
  ' "$pod" "$category")
  probe "$importer" '
    cd /data
    src="usenet/complete/$2/.$1"
    dst="media/$2/.$1"
    test "$(stat -c "%d:%i" "$src")" = "$3"
    test "$(cat "$src")" = "$1"
    test ! -e "$dst"
    test ! -L "$dst"
    mv -n "$src" "$dst"
    test ! -e "$src"
    test "$(stat -c "%d:%i" "$dst")" = "$3"
    test "$(cat "$dst")" = "$1"
    rm "$dst"
  ' "$pod" "$category" "$inode"
done
importer=
echo "Verified direct XFS downloads and both imports on aether-02."
