# Whoami

This is the small HTTP diagnostic server previously behind OAuth. It runs independently of the old reverse proxy. It echoes request details and can expose credentials or internal network information. Keep the service private and use synthetic requests without cookies or authorization headers.

No persistent storage, registry credentials or vault entries are needed. To test, set `spec.replicas` to 1 in Git and wait for readiness. Run `kubectl -n whoami port-forward svc/whoami 8080:80` and, in another terminal, `curl -fsS http://127.0.0.1:8080/`. The service maps port 80 to the unprivileged listener on 8080.

Leave the old `whoami.lucurlings.nl` route disabled unless access controls and header filtering have been reviewed. Return replicas to zero when finished.

## Release controls

The parent app tracks `main`. This child requires a manual sync and reads only top-level YAML. Review the diff before syncing, including resources that can be created while replicas are zero. Sync again after each intentional change in Git. Leave automatic pruning off during recovery.
