# One-time pre-merge trial for an installation with the original two nightly jobs.
set -euo pipefail
if [ "$#" -ne 1 ] || [ "$1" != --start ]; then
  echo "Use --start for the first shared backup"
  exit 2
fi
chart="$(dirname "$0")/../configs/nightly-backups"
k() { kubectl --context admin@aether "$@"; }
pg() { k -n postgresql "$@"; }
job=shared-postgres-backup-trial
# Require existing MinIO ingress isolation and the staged repository.
k -n watchtower get networkpolicy nightly-backups-s3 -o name
pg get secret shared-postgres-backup -o name
scheduled=$(pg get cronjob shared-postgres-backup --ignore-not-found -o name)
previous=$(pg get job "$job" --ignore-not-found -o name)
test -z "$scheduled$previous" || {
  echo "Already scheduled or tried. Inspect the existing resources."
  exit 1
}
resources=$(helm template nightly-backups "$chart")
render() { printf '%s\n' "$resources" | yq eval -o=json -I=0 "$1" -; }
policies=$(render 'select(.kind == "NetworkPolicy" and (
  (.metadata.namespace == "watchtower" and .metadata.name == "nightly-backups-shared-s3") or
  (.metadata.namespace == "postgresql" and .metadata.name == "nightly-backups-client")
))')
trial=$(render 'select(.kind == "CronJob" and .metadata.namespace == "postgresql" and .metadata.name == "shared-postgres-backup") |
  .kind = "Job" | .metadata.name = "shared-postgres-backup-trial" |
  .spec = .spec.jobTemplate.spec | .spec.backoffLimit = 0 |
  .spec.template.spec.containers[0].env += [{"name":"INITIAL_TRIAL","value":"yes"}]')
test "$(printf '%s\n' "$policies" | grep -c '^{')" -eq 2
test "$(printf '%s\n' "$trial" | grep -c '^{')" -eq 1
# Validate all three resources first. No apply, patch, delete or CronJob creation.
for mode in server none; do
  while IFS= read -r policy; do
    printf '%s\n' "$policy" | k create --dry-run="$mode" -f -
  done <<< "$policies"
  printf '%s\n' "$trial" | pg create --dry-run="$mode" -f -
done
pg wait --for=condition=complete "job/$job" --timeout=10m || {
  pg logs "job/$job" -c backup
  exit 1
}
pg logs "job/$job" -c backup
