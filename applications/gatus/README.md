# Gatus

Run one instance against the restored `/config` directory. The 2 GiB Longhorn claim can hold the configuration and SQLite history.

1. Keep replicas at zero. Copy the contents of the stopped Docker `appdata/gatus/` into the claim root, including the active YAML, SQLite database and any WAL or journal files. Confirm the configured storage path resolves under `/config` and UID/GID 1000 can read and write it.
2. Review the restored endpoints, Docker hostnames, notification destinations and external dependencies. Replace private addresses with the corresponding Kubernetes Services where applicable. Disable production alerts during rehearsal. Keep credentials out of Git. No environment secrets were referenced by Compose. If the restored configuration references environment variables, map the actual keys from 1Password before starting.
3. Confirm Gatus listens on TCP 8080. Set `spec.replicas` to 1 in Git and check `kubectl -n gatus port-forward svc/gatus 8080:8080`. Open [the local dashboard](http://127.0.0.1:8080), verify historical results and watch at least one endpoint complete a check. Test one notification before restoring alerts.
4. The previous names were `gatus.lucurlings.nl` and `status.lucurlings.nl`. Review what the dashboard reveals about private services before enabling any external route.

## Release controls

The parent app tracks `main`. This child requires a manual sync and reads only top-level YAML. Review the diff before syncing, including resources that can be created while replicas are zero. Sync again after each intentional change in Git. Leave automatic pruning off during recovery.

### Optional administrator access

**Hold this route.** The current dashboard chart removes app cookies and authorization headers. Apps with their own session cookies can lose sign-in. Test session handling privately and resolve any conflicts before adding a listener. Never forward Envoy identity tokens to an app to work around this.

The files under `exposure/` are inputs for a later Git change. Keep them out of the application sync. Do not apply these two fragments as standalone resources.

1. Complete private testing. The proposed URL is `https://gatus.lucurlings.nl`. Follow the [dashboard access guide](../../infrastructure/configs/dashboard-access/README.md) using the `aether-gatus-oidc` vault item and `aether-gatus` client ID. Add the Secret name under Authentik's `blueprints.secrets` when the generated Secret is ready.
2. Append `exposure/listener.yaml` as one item in the Envoy listener list. Merge `exposure/dashboard-values.yaml` into the dashboard chart's `values.yaml`, preserving other entries. Render the chart before committing. Verify the deny policy and `authentik Admins` binding. Keep native access controls on. The dashboard chart strips Authorization and Cookie headers. Confirm browser sessions and API calls still work in staging before publishing.
3. Verify anonymous traffic redirects, a regular account is denied, and an administrator reaches only the intended service. Use cluster DNS for integrations. No shared header or query-string bypass is configured.
The former `status` alias stays offline pending a disclosure review.
