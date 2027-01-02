# Disaster recovery

If a control plane still has quorum, replace the failed member.
For total loss, follow [Bootstrap](bootstrap.md) with the original
Talos credentials. Recover the 1Password service account token before
starting Argo CD. Reissue generated credentials as needed.

Keep stateful apps stopped until their data and credentials are
restored and verified. Git cannot recover database rows or PVC contents.
Check the [nightly i3 backups](../infrastructure/backups/README.md) for Watchtower
PostgreSQL, the shared Aether application databases and the two native Devstation
volumes. Verify the snapshot time of each dump independently. Recreate shared
roles and credentials before restoring the associated databases. Keep the
Aether vault and the MinIO HDD available during recovery.
RabbitMQ, media, other applications and etcd require separate recovery plans.

Old encrypted etcd snapshots in B2 expire under the existing lifecycle
rules. Keep the age key in Aether Infrastructure. Restoring one can
reactivate old jobs and permissions. Review those before reconnecting.

## One-time transition from etcd backups

After merging, apply the root's new retry settings. Verify the child
apps have adopted the store, Cloudflare secret and Talos policy. Do
not prune the whole root during this handover.

```bash
kubectl apply -f bootstrap/argocd/root.yaml
kubectl get applications -n argocd
kubectl get cronjobs,jobs,externalsecrets,serviceaccounts.talos.dev -n backups
```

Once the root tracks the merged revision, the new children are synced,
and no backup job is running, remove just the retired resources.

```bash
kubectl -n backups delete cronjob etcd-backup-daily etcd-backup-weekly etcd-backup-monthly --ignore-not-found
kubectl -n backups delete job etcd-backup-pre-upgrade --ignore-not-found
kubectl -n backups delete externalsecret backblaze-credentials --ignore-not-found
kubectl -n backups delete serviceaccounts.talos.dev talos-backup-secrets --ignore-not-found
kubectl -n backups delete secret backblaze-credentials talos-backup-secrets --ignore-not-found
```

Delete the old backups namespace only after checking it contains
nothing else. Retire the B2 upload key. Apply the access document
from [Bootstrap step 3](bootstrap.md#3-install-talos) to a fresh export
of the live Talos config, review the no-reboot dry run, then update
the node and its recovery copy in 1Password.
