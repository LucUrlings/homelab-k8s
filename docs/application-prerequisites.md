# Application migration prerequisites

Review this change separately. The existing PostgreSQL and 1Password Argo CD applications track `main` automatically. Merging this change can immediately reconcile credentials, grant access to the named namespaces and modify the running database cluster.

## Database roles

1. Decide which database apps to enable. For each of `umami`, `aveon` and `bugsink`, prepare the matching `<app>-postgres` item in the Aether vault. Generate a unique alphanumeric password of at least 40 characters in the `password` field. The database and app namespaces read the same item. Remove both the role and its ExternalSecret from this proposal if postponing an app.
2. Check both existing instances and available disk space. Take a recoverable backup before changing the shared cluster. The 10 GiB per instance includes Authentik, indexes, logs and WAL. Verify growth, especially before enabling error intake. Set aside separate storage for Watchtower.
3. Review the ordered host rules. A new application role may authenticate over TLS with SCRAM to its own database. Reject other host connections under these three identities, including plaintext fallback. Existing roles retain their current rules. Each app owns its Database object in `postgresql` and revokes public connect on that database.
4. After reconciliation, check `kubectl -n postgresql get externalsecrets` and `kubectl -n postgresql get cluster aether-postgres -o yaml` using the fully qualified resource name `clusters.postgresql.cnpg.io` if there is ambiguity. Check managed role status and confirm Authentik still signs in. Sync the selected app at zero replicas and test an allowed and a denied database connection before starting it.

## External Secrets

The additions allow the named namespaces to use the Aether 1Password store. This is a namespace boundary. Anyone authorized to create ExternalSecrets there can request other entries available to that vault token. Restrict resource creation and Argo CD writes to trusted admins. Omit unused namespaces before merging. Existing application service accounts receive no vault token.

Watchtower uses dedicated database credentials in its own namespace. Minecraft and Time Machine use private identity settings. rclone needs a scoped destination configuration only if export jobs are adopted. Do not copy secret values, archives or Docker environment files to Git.

## Shared media

Pick a stable NFS host and address before syncing the media apps. This review assumes one media-only NFSv4.1 tree with `media`, `usenet/complete` and `torrents/complete`. Keep server-side root squashing. Restrict TCP 2049 to trusted nodes. Test UID and GID 1000, permissions, renames and reattachment from both nodes. NFS lets pods move between clients. A single server and USB drive remain a single point of failure.

The drafts leave `nfs.aether.invalid` for deliberate replacement. They do not operate the server or touch the disk. If preserving the existing HDD, confirm the export maps to the correct directories without giving media services access to backups or MinIO. Keep Time Machine on its SMB host and use a supported local backend for object storage.

## Review and rollback

Each app has its own branch. Merging an app registers a child Application with manual sync. Nested exposure, LAN, hardware and recovery manifests stay out of sync. Test one app privately at a time. Return traffic to the old service only after stopping new writes and reconciling data. Do not drop roles, remove credentials or prune volumes while they are in use.
