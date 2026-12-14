# Disaster recovery

For a failed control-plane SSD, follow steps 1–3 of
[Bootstrap](bootstrap.md) using the original cluster credentials.

Do not run a normal bootstrap.

## Retrieve the backup

Download a known-good encrypted snapshot from the
`lucurlings-aether-backups` Backblaze B2 bucket.

Save it as `~/Downloads/backup.snap.age`.

Retrieve the decryption key from 1Password.

```bash
op document get "Aether - Backup Encryption Key" \
  --vault "Aether Infrastructure" \
  --out-file ~/.talos/aether/backup-age.key
```

## Restore etcd

```bash
age -d -i ~/.talos/aether/backup-age.key \
  -o ~/.talos/aether/restore.snapshot \
  ~/Downloads/backup.snap.age

talosctl bootstrap --nodes "$NODE_IP" \
  --recover-from ~/.talos/aether/restore.snapshot
```

## Verify

```bash
talosctl health
kubectl get nodes
kubectl get applications -n argocd
```

Etcd backups do not include persistent application data.
Snapshot restoration has not yet been tested.
