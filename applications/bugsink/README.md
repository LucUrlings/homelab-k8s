# Bugsink on Aether

[Deployment and recovery runbook](../umami-bugsink.md)

This setup assumes a fresh Bugsink database. Keep any earlier database intact.
Create a 64-character random secret in the Aether vault at bugsink/secretKey.
The Docker image applies migrations and starts the web and background processes.
Self-registration is disabled. Create the first account once, interactively.

```sh
kubectl --context admin@aether -n bugsink rollout status deploy/bugsink --timeout=6m
kubectl --context admin@aether -n bugsink exec -it deploy/bugsink -c bugsink -- bugsink-manage createsuperuser
```

Sign in via https://bugsink.lucurlings.nl with both the authorized Authentik
account and the application account. Create projects and configure clients
with their new DSNs. For collection outside the dashboard, change only the
host in each DSN to errors.lucurlings.nl after enabling the collection route.
Check actual SDK delivery with a synthetic exception. Confirm the issue appears
in the intended project without an interactive login on the SDK path.

The retention target is 10,000 events per project. It does not bound storage
in bytes. Monitor shared database usage and error rates. The temporary Snappea
queue lives inside the pod. Drain incoming work before a planned restart.
SMTP, source map uploads, and public dashboard access are outside this setup.

[Docker guide](https://www.bugsink.com/docs/docker-install/) · [Settings](https://www.bugsink.com/docs/settings/)
