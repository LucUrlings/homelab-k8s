# rclone export job

The old daily sync read a shared Docker configuration directory and deleted remote files when local files disappeared. Aether keeps each app's state on its own volume. This suspended job copies only deliberately staged, already encrypted exports to a new destination. It never mounts the node or other applications' live databases.

1. Choose a private destination and check the remote name and folder. `google-drive:homelab-exports` is a proposed destination based on the previous Compose default. Leave `suspend: true` until approved.
2. Save a scoped rclone config as the `config` field of `rclone` in the Aether vault. Verify the 1Password store is allowed for this namespace. Each job gets a writable in-memory config copy. Confirm the remote supports that token refresh model across jobs.
3. Populate the 20 GiB `rclone-exports` claim with a small encrypted export in a unique, timestamped directory. The claim starts empty. No app populates it automatically. Check capacity before choosing larger datasets. Do not copy raw PVC data or unencrypted credentials.
4. Only after approving the transfer, run a one-off job with `kubectl -n rclone create job --from=cronjob/rclone rclone-rehearsal`. Verify an independent download, checksum, decryption and restore before enabling the daily schedule. Immutable mode rejects changed objects. Define retention separately.
5. Suspend the CronJob again to prevent new runs. Check for an active Job because suspension does not interrupt one in progress.

## Release controls

The parent app tracks `main`. This child requires a manual sync and reads only top-level YAML. Review the diff before syncing, including resources that can be created while replicas are zero. Sync again after each intentional change in Git. Leave automatic pruning off during recovery.

Review the shared application prerequisites before the first sync. This namespace needs the `onepassword` store. Check the ExternalSecret conditions before starting a workload.
