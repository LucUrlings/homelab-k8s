#!/usr/bin/env bash
# Run after restoring the four apps, before resuming SABnzbd.
set -euo pipefail

ctx=$(kubectl config current-context)
[[ "$(kubectl --context="$ctx" config view --minify -o jsonpath='{.clusters[0].cluster.server}')" == https://api.aether.lucurlings.nl:6443 ]] ||
  { echo "Select Aether first." >&2; exit 1; }

in_app() {
  local app=$1
  shift
  kubectl --context="$ctx" -n "$app" exec -i "deployment/$app" -c "$app" -- s6-setuidgid abc "$@"
}

for app in sabnzbd prowlarr sonarr radarr; do
  kubectl --context="$ctx" -n "$app" rollout status "deployment/$app" --timeout=3m
  if [[ "$app" != prowlarr ]]; then
    echo "Checking $app runs on aether-02 with its local library"
    kubectl --context="$ctx" -n "$app" get pods -l "app.kubernetes.io/name=$app" -o json |
      jq -e --arg claim "$app-library-local" '
        [.items[] | select(.metadata.deletionTimestamp == null)] |
        length == 1 and .[0].spec.nodeName == "aether-02" and
        any(.[0].spec.volumes[]; .name == "library" and .persistentVolumeClaim.claimName == $claim)' >/dev/null
  fi
  echo "Checking $app storage as the app user"
  in_app "$app" sh -ec '
    grep -Eq " /config [^ ]+ rw," /proc/mounts
    test -w /config
    case "$1" in
      prowlarr) exit 0 ;;
      sabnzbd) mount=/data/usenet; categories="movies tv prowlarr"; test -w /data/usenet/incomplete ;;
      sonarr) mount=/data; categories=tv; test -w /data/media/tv ;;
      radarr) mount=/data; categories=movies; test -w /data/media/movies ;;
    esac
    grep -Eq " /library${mount#/data} $mount rw(,| ).*- xfs [^ ]+ rw(,|$)" /proc/self/mountinfo
    test -w /data/usenet/complete
    for category in $categories; do
      dir=/data/usenet/complete/$category
      if ! (test -d "$dir" && test -r "$dir" && test -w "$dir" && test -x "$dir"); then
        echo "$1 cannot access $dir as the app user" >&2
        exit 1
      fi
    done
  ' sh "$app" </dev/null
done

# Pipe the target's restored API key directly to curl on the caller.
# Only the success of each JSON check reaches the terminal.
arr_status() {
  local caller=$1 target=$2 port=$3 api=$4
  echo "Checking $caller -> $target"
  in_app "$target" sed -nE 's|.*<ApiKey>([[:alnum:]]+)</ApiKey>.*|X-Api-Key: \1|p' /config/config.xml </dev/null |
    grep . |
    in_app "$caller" curl -q -fs --noproxy '*' --max-time 10 -H @- "http://$target:$port/api/$api/system/status" |
    jq -e --arg app "$target" '(.appName | ascii_downcase) == $app' >/dev/null
}

for caller in sonarr radarr prowlarr; do
  echo "Checking $caller -> SABnzbd and confirming the queue is paused"
  in_app sabnzbd sed -nE 's/^ *api_key *= *([[:alnum:]]+) *$/apikey=\1/p' /config/sabnzbd.ini </dev/null |
    grep . |
    in_app "$caller" curl -q -fs --noproxy '*' --max-time 10 -G --data @- \
      'http://sabnzbd:8080/api?mode=queue&limit=1&output=json' |
    jq -e '.queue.paused == true' >/dev/null
  if [[ "$caller" != prowlarr ]]; then arr_status "$caller" prowlarr 9696 v1; fi
done
arr_status prowlarr sonarr 8989 v3
arr_status prowlarr radarr 7878 v3

echo "Checking Sonarr -> Jellyfin"
in_app sonarr curl -q -fs --noproxy '*' --max-time 10 http://jellyfin:8096/health </dev/null | grep -qx Healthy
echo "Storage and API checks passed. SABnzbd is paused."
