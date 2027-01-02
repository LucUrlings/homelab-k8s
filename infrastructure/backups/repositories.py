"""Prepare repositories before merge or report the latest verified snapshots."""
import argparse
import base64
import datetime as dt
import json
import os
import re
import sys
import tempfile

import provision as p

NAMESPACES = {"aether-watchtower-postgres": "watchtower", "aether-agent-devstation": "agent-devstation",
              "aether-shared-postgres": "postgresql"}
CREDENTIALS = ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "RESTIC_PASSWORD")


def pending_secret(bucket, keys):
    ns = NAMESPACES[bucket]
    name = bucket.removeprefix("aether-") + "-backup"
    args = ["kubectl", "--context", "admin@aether", "--namespace", ns]
    raw = p.run(*args, "get", "secret", name, "--ignore-not-found", "-o", "json")
    data = {field: base64.b64encode(value.encode()).decode() for field, value in zip(CREDENTIALS, keys)}
    secret = {"apiVersion": "v1", "kind": "Secret", "type": "Opaque", "immutable": True,
              "metadata": {"name": name, "namespace": ns,
                           "labels": {"app.kubernetes.io/part-of": "nightly-backups"}}, "data": data}
    existing = json.loads(raw) if raw.strip() else None
    if existing is not None:
        p.require(existing.get("immutable") and not existing["metadata"].get("deletionTimestamp")
                  and existing["metadata"].get("labels", {}).get("app.kubernetes.io/part-of") == "nightly-backups"
                  and all(existing["data"].get(k) == v for k, v in data.items()),
                  "Unexpected existing Secret " + name + ". Nothing will be replaced.")
    return args, secret, existing


def recent(snaps):
    latest = max(dt.datetime.fromisoformat(s["time"].replace("Z", "+00:00")) for s in snaps)
    hours = (dt.datetime.now(dt.timezone.utc) - latest).total_seconds() / 3600
    print(len(snaps), "verified snapshot(s). Most recent", latest.isoformat(), f"({hours:.1f} hours ago)")
    return 0 <= hours <= 30


def shared_status(snaps):
    # Detect a new database even before the first successful backup containing it.
    raw = p.run("kubectl", "--context", "admin@aether", "-n", "postgresql", "get",
                "databases.postgresql.cnpg.io", "-o", "json")
    expected = {"authentik", "aveon"}
    for db in json.loads(raw)["items"]:
        spec = db["spec"]
        if spec["cluster"]["name"] == "aether-postgres" and spec.get("ensure", "present") == "present":
            expected.add(spec["name"])
    groups = {}
    for snap in snaps:
        paths = snap["paths"]
        p.require(len(paths) == 1 and re.fullmatch(r"/(authentik|aveon|umami|bugsink)\.dump", paths[0]),
                  "Unexpected shared database backup path.")
        groups.setdefault(paths[0][1:-5], []).append(snap)
    ok = True
    for name in sorted(expected | groups.keys()):
        print(name, end=": ")
        if name not in groups:
            print("No verified snapshot yet.")
            ok = False
        else:
            ok = recent(groups[name]) and ok
    return ok


def inspect(link, bucket, keys, home, stage):
    port, proc = link
    p.require(proc.poll() is None, "MinIO tunnel closed.")
    args, secret, existing = pending_secret(bucket, keys)
    creds = dict(zip(CREDENTIALS, keys))
    addr = f"http://127.0.0.1:{port}"
    env = dict(PATH=os.environ["PATH"], HOME=home, AWS_DEFAULT_REGION="us-east-1",
               AWS_EC2_METADATA_DISABLED="true", AWS_CONFIG_FILE=os.devnull,
               AWS_SHARED_CREDENTIALS_FILE=os.devnull, AWS_PAGER="",
               RESTIC_REPOSITORY=f"s3:{addr}/{bucket}", **creds)
    def restic(*cmd):
        p.require(proc.poll() is None, "MinIO tunnel closed.")
        return p.run("restic", "--no-cache", *cmd, env=env)

    print("Checking", bucket, flush=True)
    if stage and existing is None:
        query = json.loads(p.run("aws", "--endpoint-url", addr, "--output", "json", "s3api",
                                 "list-objects-v2", "--bucket", bucket, "--max-keys", "1",
                                 "--no-paginate", env={k: v for k, v in env.items() if k.startswith("AWS_")
                                                       or k in ("PATH", "HOME")}))
        if (query.get("Name") == bucket and query.get("KeyCount") == 0
                and query.get("IsTruncated") is False and not query.get("Contents")):
            print("Initializing empty repository", bucket, flush=True)
            restic("init", "--repository-version", "2")
    config = json.loads(restic("cat", "config"))
    p.require(config.get("version") == 2 and re.fullmatch("[0-9a-f]{64}", config["id"]),
              "Check the encrypted repository.")
    secret["data"]["EXPECTED_REPOSITORY_ID"] = base64.b64encode(config["id"].encode()).decode()
    if existing is not None:
        p.require(existing["data"] == secret["data"], "Repository identity or Secret keys differ.")
    if stage:
        if existing is None:
            created = json.loads(p.run(*args, "create", "-f", "-", "-o", "json", data=json.dumps(secret)))
            p.require(created["data"] == secret["data"] and created.get("immutable"), "Check new Secret.")
        print("Repository and immutable Secret verified for", bucket)
        return True

    snaps = json.loads(restic("snapshots", "--no-lock", "--host", bucket.removeprefix("aether-"),
                              "--tag", "verified", "--json"))
    if not snaps:
        print("No verified snapshot yet.")
        return False
    healthy = shared_status(snaps) if bucket == "aether-shared-postgres" else recent(snaps)
    return existing is not None and healthy


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--stage", action="store_true")
    mode.add_argument("--status", action="store_true")
    args = parser.parse_args()
    p.require(p.run("restic", "version").startswith("restic 0.20.0 "), "Use restic 0.20.0 for setup.")
    pod = p.storage()
    with tempfile.TemporaryDirectory() as home, p.tunnel(pod) as link:
        p.verify(link)
        items = p.items()
        results = [inspect(link, bucket, tuple(p.read(items[bucket], k) for k in p.FIELDS),
                           home, args.stage) for bucket in p.BUCKETS]
        p.require(all(results), "Check the scheduled jobs, snapshot ages and backup Secrets.")


if __name__ == "__main__":
    try:
        main()
    except (Exception, KeyboardInterrupt) as exc:
        sys.exit("STOP " + type(exc).__name__ + ". Check repository staging before retrying.")
