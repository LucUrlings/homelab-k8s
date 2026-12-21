# FlareSolverr Go

The running container inventory included this standalone process outside Compose. Watchtower already has a separate helper. No active caller of this second instance was identified. Leave the deployment at zero unless a consumer is confirmed.

The Service is cluster-only and a NetworkPolicy denies incoming pod connections. Keep it off Envoy and the LAN. Verify the pinned image against the previous release, test the non-root runtime and check memory use in isolation. If needed, set one replica in Git, check startup and use `kubectl -n flaresolverr-go port-forward svc/flaresolverr-go 8191:8191` for a local health check. Restrict any future access to the exact authorized workload.

The temporary profile under `/tmp/rod` is disposable. Stop the deployment to remove it. No data restore or secrets are required.

## Release controls

The parent app tracks `main`. This child requires a manual sync and reads only top-level YAML. Review the diff before syncing, including resources that can be created while replicas are zero. Sync again after each intentional change in Git. Leave automatic pruning off during recovery.
