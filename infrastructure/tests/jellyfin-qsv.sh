#!/usr/bin/env bash
# Run from the repository root with Jellyfin paused. No PVCs or application secrets.
set -euo pipefail

image=$(yq -er '.spec.template.spec.containers[] | select(.name == "jellyfin") | .image' applications/jellyfin/deployment.yaml)
[[ "$image" == docker.io/linuxserver/jellyfin:*@sha256:* ]] || { echo "Check the Jellyfin image pin." >&2; exit 1; }

manifest() {
  JELLYFIN_IMAGE="$image" yq '.spec.containers[0].image = strenv(JELLYFIN_IMAGE)' - <<'YAML'
apiVersion: v1
kind: Pod
metadata:
  generateName: jellyfin-qsv-check-
  namespace: jellyfin
spec:
  nodeSelector:
    kubernetes.io/hostname: aether-02
  automountServiceAccountToken: false
  enableServiceLinks: false
  restartPolicy: Never
  activeDeadlineSeconds: 300
  terminationGracePeriodSeconds: 3
  securityContext:
    seccompProfile:
      type: RuntimeDefault
  containers:
    - name: check
      imagePullPolicy: IfNotPresent
      securityContext:
        runAsUser: 0
        allowPrivilegeEscalation: false
        readOnlyRootFilesystem: true
        capabilities:
          drop: ["ALL"]
          add: ["SETUID", "SETGID"]
      command: ["/bin/sh", "-ec"]
      args:
        - |
          dev=/dev/dri/renderD128
          test -c "$dev" || { echo "Missing $dev"; exit 1; }
          stat -c '%n uid=%u gid=%g mode=%a' "$dev"
          group=$(stat -c %g "$dev")
          export PATH="/command:$PATH" HOME=/tmp LIBVA_DRIVER_NAME=iHD
          # Bypassing LinuxServer init means we must select the actual device group ourselves.
          exec s6-applyuidgid -u 1000 -g 1000 -G "$group" /bin/sh -ec '
            id
            test "$(id -u)" = 1000
            dev=/dev/dri/renderD128
            test -r "$dev" && test -w "$dev" || { echo "No render device access"; exit 1; }
            ff=/usr/lib/jellyfin-ffmpeg/ffmpeg
            "$ff" -nostdin -hide_banner -xerror \
              -init_hw_device vaapi=va:"$dev" -init_hw_device qsv=qs@va -filter_hw_device qs \
              -f lavfi -i testsrc2=size=640x360:rate=30 -frames:v 30 \
              -vf format=nv12,hwupload=extra_hw_frames=32 \
              -c:v h264_qsv -b:v 2M -f h264 /tmp/check.h264
            test -s /tmp/check.h264
            "$ff" -nostdin -hide_banner -xerror \
              -init_hw_device vaapi=va:"$dev" -init_hw_device qsv=qs@va \
              -hwaccel qsv -hwaccel_device qs -hwaccel_output_format qsv \
              -c:v h264_qsv -i /tmp/check.h264 -vf hwdownload,format=nv12 \
              -frames:v 30 -f null -
            echo "Intel Quick Sync H.264 encode and decode passed."
          '
      resources:
        requests:
          cpu: 50m
          memory: 128Mi
        limits:
          memory: 1Gi
          gpu.intel.com/i915: "1"
      volumeMounts:
        - name: scratch
          mountPath: /tmp
  volumes:
    - name: scratch
      emptyDir:
        sizeLimit: 64Mi
YAML
}

if [[ ${1:-} == --render ]]; then
  manifest
  exit
fi
[[ $# == 0 ]] || { echo "Usage: bash $0 [--render]" >&2; exit 1; }

kubectl -n intel-gpu rollout status daemonset/intel-gpu-plugin --timeout=180s
[[ $(kubectl -n jellyfin get deploy jellyfin -o jsonpath='{.spec.replicas}') == 0 ]] || {
  echo "Run the GPU check while Jellyfin is paused." >&2
  exit 1
}
for attempt in {1..30}; do
  count=$(kubectl get node aether-02 -o json | jq -r '.status.allocatable["gpu.intel.com/i915"] // "0"')
  [[ "$count" == 1 ]] && break
  sleep 2
done
if [[ "$count" != 1 ]]; then
  kubectl -n intel-gpu logs daemonset/intel-gpu-plugin --tail=40
  echo "Expected one i915 device on aether-02." >&2
  exit 1
fi

pod=$(manifest | kubectl -n jellyfin create -f - -o name)
echo "Checking $pod on aether-02"
cleanup() {
  kubectl -n jellyfin delete "$pod" --ignore-not-found --timeout=60s
}
trap cleanup EXIT
for attempt in {1..150}; do
  phase=$(kubectl -n jellyfin get "$pod" -o jsonpath='{.status.phase}')
  case "$phase" in
    Succeeded|Failed) break ;;
  esac
  sleep 2
done
if [[ "$phase" != Succeeded ]]; then
  kubectl -n jellyfin describe "$pod"
  kubectl -n jellyfin logs "$pod" || true
  exit 1
fi
kubectl -n jellyfin logs "$pod"
