# Time Machine on the NUC

One Mac backs up over SMB3 to `/var/mnt/storage/timemachine` on the 22 TB XFS disk on `aether-02`. This is a separate directory alongside `library`. Samba advertises 2 TB for backups. Its [size estimate](https://www.samba.org/samba/docs/current/man-html/vfs_fruit.8.html) and the static PV binding do not reserve space or enforce an XFS quota. Monitor free space on the shared disk.

The Argo CD application uses manual sync and reads only top-level YAML. Initially the deployment has zero replicas and no Service. Keep `manual/` and `lan/` outside the first sync.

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

3. In the Aether 1Password vault, create the `timemachine` item with fields `username`, `group` and `password`. Use `timemachine` for both names and generate a long, unique alphanumeric password. Never commit credentials. After the `onepassword` application syncs, manually sync `timemachine` without pruning.

```bash
kubectl -n timemachine wait --for=condition=Ready externalsecret/timemachine --timeout=3m
kubectl -n timemachine get pvc timemachine
```

## Start privately

After the Secret is ready and the claim is bound to `timemachine-hdd`, set `spec.replicas` to 1 in Git and manually sync. The startup check requires the writable XFS subdirectory with the prepared permissions. Check the node, mount, Samba share and extended attribute test before exposing TCP 445.

```bash
kubectl -n timemachine rollout status deployment/timemachine --timeout=5m
kubectl -n timemachine get pods -o wide
kubectl -n timemachine exec deployment/timemachine -c timemachine -- grep ' /opt/timemachine ' /proc/self/mountinfo
kubectl -n timemachine exec deployment/timemachine -c timemachine -- testparm -s --section-name=TimeMachine
kubectl -n timemachine logs deployment/timemachine -c timemachine | grep -i xattr
```

## Enable private backups

1. Confirm `192.168.1.243` is unused in both UniFi and `kubectl get services -A`. Keep TCP 445 off the WAN. The service allows the home LAN (`192.168.1.0/24`) and the Mac's current WireGuard address (`192.168.2.2/32`). Confirm the address still belongs to this Mac. If it changes, update both `spec.loadBalancerSourceRanges` in the Service and `spec.ingress[0].fromCIDR` in the Cilium policy. On the UDM, allow this VPN client to reach the share and block other VPN clients before any source translation. No HTTPRoute, public DNS or port forwarding is required.
2. In a separate Git change, move `applications/timemachine/lan/service-lan.yaml` up to `applications/timemachine/service-lan.yaml`. Manually sync and verify the external address and absence of NodePorts with `kubectl -n timemachine get svc timemachine-lan`.
3. At home, use Finder → Go → Connect to Server → `smb://192.168.1.243/TimeMachine`. Sign in with the SMB credentials. In System Settings → General → Time Machine, add the share and enable encrypted backups. Save the encryption passphrase separately in 1Password. Complete the first backup on the LAN and restore a test file.
4. Over the routed VPN, check `nc -vz 192.168.1.243 445` and connect in Finder using the same address. Automatic discovery can be unavailable across subnets. Verify access from an unrelated network is blocked.

To take the service offline, finish the active backup, eject the share, set replicas back to zero in Git and sync. Retain the claim and PV. If retiring the LAN address, explicitly prune only the LAN Service after moving its manifest back under `lan/`.
