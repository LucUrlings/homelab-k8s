# Wizarr

One writer with a `Recreate` rollout. Internal address `http://wizarr.wizarr.svc.cluster.local:5690`. The image digest is a review candidate. Match it to the original build before opening an existing database, especially if the tag is `latest`.

## Restore and start

1. Check the image and storage, then manually sync the Argo CD application with the deployment at zero. Verify the `wizarr-config` Longhorn claim (1Gi) is bound.
2. With the old app stopped, copy the contents of `appdata/wizarr/` into the root of that claim. Keep the original archive intact, include hidden files and any SQLite WAL and SHM files, and verify the copy. The pod mounts this at `/data/database`. Verify the entrypoint and ownership on a copy of the Wizarr database before starting.
3. After the restore, change `replicas` to one in Git and sync. Use `kubectl -n wizarr port-forward svc/wizarr 18080:5690` to test locally. Keep credentials and recovered config outside Git.

Restore the database and application keys before login, then point the media server to `http://jellyfin.jellyfin.svc.cluster.local:8096`. Check Seerr integration against `http://seerr.seerr.svc.cluster.local:5055`. Validate that guest links grant the intended library permissions only. Keep invitations private until a guest flow is agreed. The optional administrator route blocks unauthenticated invite recipients.

To roll back, close any active route and stop the new writer. Recover a clean pre-migration copy before restarting an older release. Keep all claims.

## Release controls

The parent app tracks `main`. This child requires a manual sync and reads only top-level YAML. Review the diff before syncing, including resources that can be created while replicas are zero. Sync again after each intentional change in Git. Leave automatic pruning off during recovery.

### Optional administrator access

**Hold this route.** The current dashboard chart removes app cookies and authorization headers. Apps with their own session cookies can lose sign-in. Test session handling privately and resolve any conflicts before adding a listener. Never forward Envoy identity tokens to an app to work around this.

The files under `exposure/` are inputs for a later Git change. Keep them out of the application sync. Do not apply these two fragments as standalone resources.

1. Complete private testing. The proposed URL is `https://wizarr.lucurlings.nl`. Follow the [dashboard access guide](../../infrastructure/configs/dashboard-access/README.md) using the `aether-wizarr-oidc` vault item and `aether-wizarr` client ID. Add the Secret name under Authentik's `blueprints.secrets` when the generated Secret is ready.
2. Append `exposure/listener.yaml` as one item in the Envoy listener list. Merge `exposure/dashboard-values.yaml` into the dashboard chart's `values.yaml`, preserving other entries. Render the chart before committing. Verify the deny policy and `authentik Admins` binding. Keep native access controls on. The dashboard chart strips Authorization and Cookie headers. Confirm browser sessions and API calls still work in staging before publishing.
3. Verify anonymous traffic redirects, a regular account is denied, and an administrator reaches only the intended service. Use cluster DNS for integrations. No shared header or query-string bypass is configured.
