# Time Machine on the NUC

One Mac backs up over SMB3 to `/var/mnt/storage/timemachine` on the 22 TB XFS disk on `aether-02`. This is a separate directory alongside `library`. Samba advertises 2 TB for backups. Its [size estimate](https://www.samba.org/samba/docs/current/man-html/vfs_fruit.8.html) and the static PV binding do not reserve space or enforce an XFS quota. Monitor free space on the shared disk.

Time Machine syncs manually. Merging registers the Argo CD application. A single manual sync deploys one Samba pod on the NUC and the LAN and VPN Service. The Service may get its IP before Samba is ready. Kubernetes routes connections to the pod once its TCP readiness probe passes. The one-time directory Job under `manual/` stays outside the sync.

## Before the first sync

- In UniFi, check that `192.168.1.243` is free and excluded from DHCP. Check that no Kubernetes Service uses the address with `kubectl get services -A`.
- Confirm the Mac still has WireGuard address `192.168.2.2/32`. The external source ranges allow this client and the home LAN (`192.168.1.0/24`). If the Mac's address changes, update both `spec.loadBalancerSourceRanges` in the Service and `spec.ingress[0].fromCIDR` in the Cilium policy.
- Route the Mac's VPN traffic to `192.168.1.243` on TCP 445. On the UDM, block other VPN clients before any source translation. Keep TCP 445 off the WAN. Use the share directly over SMB.

## Prepare the disk and credentials

1. Use the Aether context. Confirm `u-storage` is ready on the NUC, mapped to the 22 TB disk and mounted at `/var/mnt/storage`. Stop if the mount is missing or the identity is uncertain.

```bash
talosctl -n 192.168.1.126 get volumestatus u-storage
talosctl -n 192.168.1.126 mounts | grep '/var/mnt/storage$'
talosctl -n 192.168.1.126 ls /var/mnt/storage
```

2. Only for a **missing** directory, review and run the one-time Job below. Its temporary `kube-system` pod needs host directory access. It checks the XFS mount and size, creates only `timemachine` as `1000:1000` with mode `0700` and refuses any existing path. The Job expires after ten minutes. For an existing backup, inspect the owner, mode and contents before proceeding.

```bash
kubectl create -f applications/timemachine/manual/prepare-directory.yaml &&
kubectl -n kube-system wait --for=condition=complete job/prepare-timemachine-directory --timeout=3m &&
kubectl -n kube-system logs job/prepare-timemachine-directory
```

3. Verify that the Aether 1Password vault contains the `timemachine` item with fields `username`, `group` and `password`. Use `timemachine` for both names and a long, unique alphanumeric password. Never commit credentials.

## Start and verify the share

Once the `onepassword` application has synced and the checks above pass, manually sync the full `timemachine` application without pruning. The init container checks the mount and permissions. The image creates the Samba user with the backup folder as its home, so the container restores mode `0700` before starting Samba.

```bash
kubectl -n timemachine wait --for=condition=Ready externalsecret/timemachine --timeout=3m
kubectl -n timemachine get pvc timemachine
kubectl -n timemachine rollout status deployment/timemachine --timeout=5m
kubectl -n timemachine get pods -o wide
kubectl -n timemachine exec deployment/timemachine -c timemachine -- grep ' /opt/timemachine ' /proc/self/mountinfo
kubectl -n timemachine exec deployment/timemachine -c timemachine -- stat -c '%u:%g:%a' /opt/timemachine
kubectl -n timemachine exec deployment/timemachine -c timemachine -- testparm -s --section-name=TimeMachine
kubectl -n timemachine logs deployment/timemachine -c timemachine | grep -i xattr
kubectl -n timemachine get svc timemachine-lan
```

Expect `timemachine-hdd` bound, the pod on `aether-02`, XFS with `1000:1000:700`, a successful extended attribute test and `192.168.1.243` on TCP 445 without a NodePort. Before the first backup, restart the deployment once and repeat the checks to verify a new pod can use the same directory.

## Back up the Mac

1. At home, use Finder → Go → Connect to Server → `smb://192.168.1.243/TimeMachine`. Sign in with the SMB credentials. In System Settings → General → Time Machine, add the share and enable encrypted backups. Save the encryption passphrase separately in 1Password. Complete the first backup on the LAN and restore a test file.
2. While away from the LAN, connect to WireGuard, check `nc -vz 192.168.1.243 445` and connect in Finder using the same address. Automatic discovery can be unavailable across subnets. Verify access from an unrelated network is blocked.

To take the share offline, finish any active backup, eject the share, set replicas to zero in Git and sync. Retain the claim and PV. To release the address, remove the Service manifest in Git and explicitly prune only `Service/timemachine-lan`.
