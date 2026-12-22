# Seerr

One writer with a `Recreate` rollout. Internal address `http://seerr.seerr.svc.cluster.local:5055`. The image digest is a review candidate. Match it to the original build before opening an existing database, especially if the tag is `latest`.

## Restore and start

1. Check the image and storage, then manually sync the Argo CD application with the deployment at zero. Verify the `seerr-config` Longhorn claim (2Gi) is bound.
2. With the old app stopped, copy the contents of `appdata/seerr/` into the root of that claim. Keep the original archive intact, include hidden files and any SQLite WAL and SHM files, and verify the copy. The pod mounts this at `/app/config`. Confirm the restored directory is writable by UID and GID 1000.
3. After the restore, change `replicas` to one in Git and sync. Use `kubectl -n seerr port-forward svc/seerr 18080:5055` to test locally. Keep credentials and recovered config outside Git.

Keep the full `/app/config` tree, including the SQLite database, settings, users and request history. Run as the image's node user (1000). Reconnect Jellyfin at `http://jellyfin.jellyfin.svc.cluster.local:8096`. Configure Sonarr at `sonarr.sonarr.svc.cluster.local:8989` and Radarr at `radarr.radarr.svc.cluster.local:7878` using private API keys. Verify sign-in as a regular user and check request permissions, profiles and root folders before approving a test request. Keep both former hostnames.

To roll back, close any active route and stop the new writer. Recover a clean pre-migration copy before restarting an older release. Keep all claims.

## Release controls

The parent app tracks `main`. This child requires a manual sync and reads only top-level YAML. Review the diff before syncing, including resources that can be created while replicas are zero. Sync again after each intentional change in Git. Leave automatic pruning off during recovery.

### Optional public access

Proposed hostnames are `seerr.lucurlings.nl`, `jellyseerr.lucurlings.nl`. Verify Jellyfin sign-in, permissions for ordinary users and the admin account. Disable unwanted open registration.

After private testing, add `gateway.lucurlings.nl/allow: "true"` to the managed namespace labels in the Argo CD Application and move `exposure/route.yaml` beside `service.yaml` in a reviewed change. Sync and check `Accepted` and `ResolvedRefs`. Verify an anonymous client sees only the intended pages. To close public access, remove the route from Git and explicitly prune that HTTPRoute before removing the label.
