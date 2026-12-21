# Time Machine over SMB

Decide which machine owns the backup disk first. If the HDD stays on another host, keep its existing Time Machine compatible SMB service there and leave this deployment disabled. An NFS export for media can coexist with that choice. Never re-export that NFS mount to Time Machine or let two SMB servers write the same sparsebundle.

## Directly attached HDD option

1. Confirm the original volume identity and backup history. Mount the existing filesystem on exactly one node and verify the host and kubelet see `/var/mnt/storage/timemachine` on the intended disk. Avoid formatting or creating an empty fallback on the SSD. Give only that node the label `storage.lucurlings.nl/media=true`. Keep replicas at zero until verified.
2. The static `timemachine-hdd` volume retains data and binds only to the matching claim. The 1 TiB capacity is a scheduling value. Samba inherits the old `VOLUME_SIZE_LIMIT` of 1,000,000,000,000 bytes. Check actual free space and filesystem limits separately. The local volume depends on this node.
3. In the Aether vault set `timemachine/username`, `timemachine/group` and `timemachine/password` to match the old share. Check the ExternalSecret is Ready. Verify UID/GID 1000, permissions and extended attributes on the disk first. Recursive permission changes are disabled.
4. The Samba image starts as root to set up accounts and bind TCP 445. Review the baseline pod security requirement. Set `spec.replicas` to 1 in Git, check startup and verify the share points at the expected directory. The old host network and automatic LAN discovery are omitted.
5. For LAN access move `lan/service-lan.yaml` next to `service.yaml` in Git. Check `kubectl -n timemachine get svc timemachine-lan` for the Cilium address. Restrict SMB and NodePorts at the firewall and keep them off the WAN. In Finder connect to `smb://<LAN-IP>/TimeMachine`. Verify existing backups are visible, perform a small test backup and restore an individual file before retiring the old setup.

Disconnect clients and stop the pod before moving the disk or switching back.

## Release controls

The parent app tracks `main`. This child requires a manual sync and reads only top-level YAML. Review the diff before syncing, including resources that can be created while replicas are zero. Sync again after each intentional change in Git. Leave automatic pruning off during recovery.

Review the shared application prerequisites before the first sync. This namespace needs the `onepassword` store. Check the ExternalSecret conditions before starting a workload.
