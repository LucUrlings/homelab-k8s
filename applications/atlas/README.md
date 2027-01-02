# Atlas Expeditions Through Time

The public GHCR images are pinned by digest. The frontend serves the site and proxies API requests to `atlas-backend:8080`. Only `atlas-frontend:80` should be routed to `atlas.lucurlings.nl`. A namespace network policy limits inbound backend connections to frontend pods. No persistent data or new vault items are required by the Compose setup.

1. Check that the selected images match the expected release. The frontend starts nginx as root with reduced capabilities and writes the generated sitemap at startup. Review the baseline pod security requirement and `ATLAS_SITE_URL` first.
2. Set `spec.replicas` to 1 in the backend deployment in Git. Wait for readiness and test `/health` using `kubectl -n atlas port-forward svc/atlas-backend 8080:8080`.
3. Set the frontend to 1 and run `kubectl -n atlas port-forward svc/atlas-frontend 8081:80`. Check [the frontend health endpoint](http://127.0.0.1:8081/healthz), load the site, open an expedition and inspect browser API requests. Verify in-cluster name resolution and the nginx upstream if API calls fail.
4. Once tested, consider two replicas of each for availability. Confirm pod placement and test HTTPS before retiring the old route. To roll back, restore the previous image digests or return traffic to the previous deployment.

The image's original nginx configuration uses Docker DNS at `127.0.0.11` and an upstream named `backend`. The mounted ConfigMap keeps the `/api/` prefix, resolves the Kubernetes Service at nginx startup and assumes HTTPS termination at Envoy. Restart the frontend deployment after changing the mounted configuration or recreating the backend Service with a different ClusterIP.

## Release controls

The parent app tracks `main`. This child requires a manual sync and reads only top-level YAML. Review the diff before syncing, including resources that can be created while replicas are zero. Sync again after each intentional change in Git. Leave automatic pruning off during recovery.

### Optional public access

Proposed hostnames are `atlas.lucurlings.nl`. Only the frontend should receive public requests. Check that the proxied API exposes only intended operations.

After private testing, add `gateway.lucurlings.nl/allow: "true"` to the managed namespace labels in the Argo CD Application and move `exposure/route.yaml` beside `service.yaml` in a reviewed change. Sync and check `Accepted` and `ResolvedRefs`. Verify an anonymous client sees only the intended pages. To close public access, remove the route from Git and explicitly prune that HTTPRoute before removing the label.
