# LazyLibrarian

One writer with a `Recreate` rollout. Internal address `http://lazylibrarian.lazylibrarian.svc.cluster.local:5299`. The image digest is a review candidate. Match it to the original build before opening an existing database, especially if the tag is `latest`.

## Shared library

Before first sync replace `nfs.aether.invalid` and confirm the NFSv4.1 path `/library` in `library.yaml`. Use an address resolvable by both Talos hosts. The proposed export `/library` maps to a dedicated media and downloads tree on the storage host. It must exclude Watchtower, Time Machine, credentials and unrelated folders. This draft never prepares or formats a drive.

Restrict the export to trusted nodes, keep root squashing and verify each mount from both nodes with UID and GID 1000. Prepare all directories in advance. The 1 TiB static binding value is bookkeeping for Kubernetes. Actual capacity is shared and controlled on the server. Losing the server interrupts access on every node.

| NFS directory | Container path | Access |
| --- | --- | --- |
| `/library/torrents/complete` | `/downloads/torrents` | Read and write |
| `/library/usenet/complete/audio` | `/downloads/usenet/audio` | Read and write |
| `/library/usenet/complete/books` | `/downloads/usenet/books` | Read and write |
| `/library/media/books` | `/books` | Read and write |
| `/library/media/audiobooks` | `/audiobooks` | Read and write |

## Restore and start

1. Check the image and storage, then manually sync the Argo CD application with the deployment at zero. Verify the `lazylibrarian-config` Longhorn claim (2Gi) is bound.
2. With the old app stopped, copy the contents of `appdata/lazylibrarian/` into the root of that claim. Keep the original archive intact, include hidden files and any SQLite WAL and SHM files, and verify the copy. The pod mounts this at `/config`. The LinuxServer entrypoint starts as root and drops to UID and GID 1000. Verify ownership and initialization under the baseline policy.
3. After the restore, change `replicas` to one in Git and sync. Use `kubectl -n lazylibrarian port-forward svc/lazylibrarian 18080:5299` to test locally. Keep credentials and recovered config outside Git.

Recheck the book and audiobook libraries, download mappings and import permissions. Test one book in a temporary category and confirm the SABnzbd and Prowlarr API settings use cluster DNS. The previous optional Calibre and FFmpeg startup mods are left off pending an image and compatibility review. Check conversion support before scheduling automatic conversions.

To roll back, close any active route and stop the new writer. Recover a clean pre-migration copy before restarting an older release. Keep all claims.

## Release controls

The parent app tracks `main`. This child requires a manual sync and reads only top-level YAML. Review the diff before syncing, including resources that can be created while replicas are zero. Sync again after each intentional change in Git. Leave automatic pruning off during recovery.

### Optional administrator access

**Hold this route.** The current dashboard chart removes app cookies and authorization headers. Apps with their own session cookies can lose sign-in. Test session handling privately and resolve any conflicts before adding a listener. Never forward Envoy identity tokens to an app to work around this.

The files under `exposure/` are inputs for a later Git change. Keep them out of the application sync. Do not apply these two fragments as standalone resources.

1. Complete private testing. The proposed URL is `https://lazylibrarian.lucurlings.nl`. Follow the [dashboard access guide](../../infrastructure/configs/dashboard-access/README.md) using the `aether-lazylibrarian-oidc` vault item and `aether-lazylibrarian` client ID. Add the Secret name under Authentik's `blueprints.secrets` when the generated Secret is ready.
2. Append `exposure/listener.yaml` as one item in the Envoy listener list. Merge `exposure/dashboard-values.yaml` into the dashboard chart's `values.yaml`, preserving other entries. Render the chart before committing. Verify the deny policy and `authentik Admins` binding. Keep native access controls on. The dashboard chart strips Authorization and Cookie headers. Confirm browser sessions and API calls still work in staging before publishing.
3. Verify anonymous traffic redirects, a regular account is denied, and an administrator reaches only the intended service. Use cluster DNS for integrations. No shared header or query-string bypass is configured.
The former `ll` alias stays offline until a matching protected listener is approved.
