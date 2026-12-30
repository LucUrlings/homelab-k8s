# Recover the private RabbitMQ broker

This is a disaster recovery procedure for empty storage. The online manifests
select management access and one replica. For an isolated restore first use
the stopped deployment with the recovery label from `e4c173f`. Do not start
the online deployment against unverified data or repeat this on a restored claim.

The December 21 volume contains 18 historical node directories. The archived
Compose file pins `rabbit@8fd9d719d85a` and defaults to 4.2.9 Alpine (UID 100,
GID 101). Only this node has December file timestamps. An environment override could change those defaults. The broker was likely
stopped for the backup, but these files cannot prove a consistent snapshot.
Restore the complete volume and keep the node stores separate.
[RabbitMQ requires the original node name](https://www.rabbitmq.com/docs/4.2/backup).
Leave all Watchtower applications stopped. The recovery NetworkPolicy blocks
network access, including management. The broker resolves its own short hostname
via the pod hosts file. The old account and permissions come from the restored
database. Check that the application secret matches them privately.

The verified archive contains 18 node stores and the original cookie with mode
0400, owned by UID 100 and GID 101. This procedure accepts only that exact
December 21 archive. From `applications/watchtower`, check its digest again.

```sh
BACKUP=/Volumes/backup/Aether
(
  set -euo pipefail
  cd "$BACKUP"
  printf '%s  rabbitmq/watchtower.tar\n' c1aa2d99dbaa0b764acd7b615592d815112983a98bde52c8293553d905f59b21 | shasum -a 256 -c -
)
```

Run once against a **fresh** claim.
The helper writes under a private staging directory and only publishes the
verified store. If anything fails, stop and inspect before retrying. Never
merge a partial restore into an existing store.

```sh
(
  set -euo pipefail
  test "$(kubectl config current-context)" = admin@aether
  kubectl -n watchtower get networkpolicy watchtower-recovery
  kubectl -n watchtower get deploy -o json | jq -e '
    any(.items[]; .metadata.name=="watchtower-rabbitmq") and
    all(.items[]; .spec.replicas==0 and (.status.replicas // 0)==0)'
  kubectl -n watchtower get pvc watchtower-rabbitmq -o json | jq -e '
    .status.phase=="Bound" and .spec.storageClassName=="longhorn" and
    .spec.resources.requests.storage=="2Gi"'
  kubectl -n watchtower get pods -o json | jq -e '
    all(.items[].spec.volumes[]?; .persistentVolumeClaim.claimName!="watchtower-rabbitmq")'
  expected=$(awk 'NR==1 {print $1}' "${BACKUP:?}/rabbitmq.sha256")
  test "$expected" = c1aa2d99dbaa0b764acd7b615592d815112983a98bde52c8293553d905f59b21
  kubectl create -f manual/rabbitmq-restore.yaml
  kubectl -n watchtower wait --for=condition=Ready pod/rabbitmq-restore --timeout=3m
  kubectl -n watchtower exec -i rabbitmq-restore -- sh -ec '
    umask 077
    cat >/staging/broker.tar
    printf "%s  /staging/broker.tar\n" "$1" | sha256sum -c -
    cd /claim/.incoming
    tar --numeric-owner --no-same-owner -xpf /staging/broker.tar
    tar --numeric-owner -df /staging/broker.tar >/dev/null
    chmod 0700 .
    test -s .erlang.cookie
    chmod 400 .erlang.cookie
    test -s mnesia/rabbit@8fd9d719d85a/rabbit_serial
    test -s mnesia/rabbit@8fd9d719d85a-feature_flags
    echo rabbit@8fd9d719d85a > .restored-node
    cd /claim
    test ! -e store
    mv .incoming store
  ' sh "$expected" < "$BACKUP/rabbitmq/watchtower.tar"
  kubectl -n watchtower delete pod rabbitmq-restore --timeout=2m
)
```

## Isolated test

Keep Git at zero replicas. Scale up only the isolated broker.
Do not sync during the test.

```sh
test "$(kubectl config current-context)" = admin@aether &&
kubectl -n watchtower get deployment watchtower-rabbitmq -o json | jq -e '
  .spec.template.metadata.labels["watchtower.lucurlings.nl/recovery"]=="true" and
  .spec.template.spec.hostname=="8fd9d719d85a"' &&
kubectl -n watchtower scale deployment/watchtower-rabbitmq --current-replicas=0 --replicas=1 &&
kubectl -n watchtower rollout status deployment/watchtower-rabbitmq --timeout=6m &&
kubectl -n watchtower exec deployment/watchtower-rabbitmq -c rabbitmq -- sh -ec '
  rabbitmq-diagnostics -q check_running
  rabbitmqctl -q list_vhosts name
  rabbitmqctl -q list_queues -p / name messages_ready messages_unacknowledged consumers
'
```

Compare queue names and depths privately with the backup inventory. Check each
additional vhost separately. Require zero consumers and unacknowledged deliveries.
An unexpectedly empty broker is a failed restore. Stop it after inspection.

```sh
kubectl -n watchtower scale deployment/watchtower-rabbitmq --replicas=0
```

After approval, replace the broker pod's `recovery` label in Git with
`watchtower.lucurlings.nl/management: "true"` for management access from the
web pod only. Keep AMQP consumers stopped until the database and queues have
been reconciled. Keep the helper out of Argo CD.
