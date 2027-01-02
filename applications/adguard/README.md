# AdGuard Home

Use a single writer. The 2 GiB Longhorn claim holds the old `conf` and `work` directories. Both the web UI on TCP 3000 and DNS on TCP/UDP 53 start behind a ClusterIP. No DHCP service is configured.

1. Leave replicas at zero. From a consistent copy of `appdata/adguard`, restore `conf/AdGuardHome.yaml` and `work/` at the claim root. The live migration archive needed a separate supplement for the YAML. Check which copy is current, preserve admin credentials privately and grant UID/GID 1000 write access to both directories. No new vault item is required.
2. Review upstream resolvers, rewrites, credentials and query log retention. Replace Docker or host-specific addresses. Bind DNS to port 53 on the pod's interfaces and the UI to port 3000. Disable DHCP. Keep independent upstream DNS available to the Talos nodes and CoreDNS.
3. Set `spec.replicas` to 1 in Git. Inspect the UI via `kubectl -n adguard port-forward svc/adguard 3000:3000`. Verify resolution over TCP and UDP from a pod, then test a blocked domain. Readiness checks only the DNS TCP listener.
4. For LAN clients, move `lan/service-lan.yaml` up next to `service.yaml` in Git. The extra Service asks Cilium for a LAN address and exposes only DNS. Check `kubectl -n adguard get svc adguard-lan`. Reserve a stable free service address before changing DHCP settings. Verify `dig @<LAN-IP> example.org` and `dig +tcp @<LAN-IP> example.org` from a test device first. Check how client IPs appear when traffic crosses nodes.

Keep port 53 off the WAN. Verify LAN firewall rules and NodePort reachability separately. Keep the prior DNS settings handy for rollback and monitor disk usage.

## Release controls

The parent app tracks `main`. This child requires a manual sync and reads only top-level YAML. Review the diff before syncing, including resources that can be created while replicas are zero. Sync again after each intentional change in Git. Leave automatic pruning off during recovery.
