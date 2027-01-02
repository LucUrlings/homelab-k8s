# Minecraft Java server

This preserves the Compose Fabric 26.3 settings, five Modrinth projects, ten player cap and 4096M Java heap. Allow headroom above the heap for the JVM. The 8 GiB Longhorn claim holds the world and server files.

1. Keep replicas at zero. Verify the [Minecraft EULA](https://aka.ms/MinecraftEULA) still applies to your use. The draft carries over the explicit `EULA=TRUE` from Compose. Leave the server off unless you agree.
2. Put approved player names in the Aether vault item `minecraft`, field `whitelist`, one per line. Confirm `kubectl -n minecraft get externalsecret minecraft` shows Ready. Review old `whitelist.json` and `ops.json` too. Keep online authentication and whitelist enforcement enabled.
3. With the old server stopped, restore a consistent copy of `internal-storage/minecraft/` into the claim root. Preserve the world, mods and server configuration and check UID/GID 1000 access. Confirm the world version, Java runtime and mod compatibility before boot. Keep a separate copy in case the game upgrades the world. Check the independent Minecraft backup directory separately.
4. Set `spec.replicas` to 1 in Git. Inspect startup logs, wait for `mc-health` and check for a clean world load. Test via `kubectl -n minecraft port-forward svc/minecraft 25565:25565` and connect to localhost. Verify allowed and excluded players and confirm a saved change survives a graceful restart.
5. Optionally move `lan/service-lan.yaml` next to `service.yaml` in Git. Check `kubectl -n minecraft get svc minecraft-lan` for the Cilium address. This is Java TCP 25565 only. RCON is disabled. Keep NodePorts restricted and do not forward game traffic from the WAN without a separate review.

## Release controls

The parent app tracks `main`. This child requires a manual sync and reads only top-level YAML. Review the diff before syncing, including resources that can be created while replicas are zero. Sync again after each intentional change in Git. Leave automatic pruning off during recovery.

Review the shared application prerequisites before the first sync. This namespace needs the `onepassword` store. Check the ExternalSecret conditions before starting a workload.
