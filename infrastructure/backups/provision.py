"""One-time setup on the operator's Mac. --check reads existing scoped items only."""
import argparse
from contextlib import contextmanager
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import select
import subprocess as sp
import sys
import tempfile

BUCKETS = ("aether-watchtower-postgres", "aether-agent-devstation", "aether-shared-postgres")
ADMIN = "watchtower-minio"
TAG = "aether-backups-v1"
FIELDS = ("accessKey", "secretKey", "password")
KUBE = ["kubectl", "--context", "admin@aether", "-n", "watchtower"]


def require(ok, message):
    if not ok:
        raise SystemExit("STOP " + message)


def run(*args, env=None, data=None, expected_error=None):
    # Never echo command output, exceptions or subprocess stderr. Some tools reflect secrets.
    result = sp.run(args, input=data, env=env, capture_output=True, text=True, timeout=90)
    if expected_error:
        require(result.returncode and f"({expected_error})" in result.stderr,
                "Could not confirm the expected S3 denial or missing policy.")
        return
    require(result.returncode == 0, args[0] + " failed. Check the last reported step.")
    return result.stdout


def storage():
    require(run("kubectl", "config", "current-context").strip() == "admin@aether",
            "Select admin@aether first.")
    pv = json.loads(run(*KUBE, "get", "pv", "watchtower-objects", "-o", "json"))
    claim = pv["spec"]["claimRef"]
    require(pv["status"]["phase"] == "Bound" and claim["namespace"] == "watchtower"
            and claim["name"] == "watchtower-objects" and not pv["metadata"].get("deletionTimestamp")
            and pv["spec"]["local"]["path"] == "/var/mnt/storage/watchtower-minio",
            "Check the MinIO HDD volume.")
    pvc = json.loads(run(*KUBE, "get", "pvc", "watchtower-objects", "-o", "json"))
    require(pvc["status"]["phase"] == "Bound" and not pvc["metadata"].get("deletionTimestamp")
            and pvc["metadata"]["uid"] == claim["uid"] and pvc["spec"]["volumeName"] == "watchtower-objects",
            "Check the MinIO HDD claim.")
    pods = json.loads(run(*KUBE, "get", "pods", "-l", "app.kubernetes.io/name=watchtower-minio",
                          "-o", "json"))["items"]
    require(len(pods) == 1, "Expected exactly one MinIO pod.")
    pod = pods[0]
    spec, status = pod["spec"], pod["status"]
    require(not pod["metadata"].get("deletionTimestamp") and spec["nodeName"] == "aether-02"
            and any(v["name"] == "data" and v.get("persistentVolumeClaim", {}).get("claimName")
                    == claim["name"] for v in spec["volumes"])
            and any(c["name"] == "check-storage" and c["state"].get("terminated", {}).get("exitCode") == 0
                    for c in status["initContainerStatuses"])
            and any(c["name"] == "minio" and any(v["name"] == "data" and v["mountPath"] == "/data"
                    and v.get("subPath") == "data" for v in c["volumeMounts"]) for c in spec["containers"])
            and any(c["name"] == "minio" and c["ready"] for c in status["containerStatuses"]),
            "Require ready MinIO and a successful HDD mount check on aether-02.")
    return pod["metadata"]["name"]


@contextmanager
def tunnel(pod):
    # Pin the verified backend of watchtower-minio instead of selecting a different pod on rollout.
    with sp.Popen(KUBE + ["port-forward", "--address", "127.0.0.1", "pod/" + pod, ":9000"],
                  stdout=sp.PIPE, stderr=sp.DEVNULL) as proc:
        try:
            require(select.select([proc.stdout], [], [], 30)[0], "Tunnel timed out.")
            match = re.fullmatch(rb"Forwarding from 127\.0\.0\.1:(\d+) -> 9000", proc.stdout.readline().strip())
            require(match and proc.poll() is None, "Check the MinIO tunnel.")
            port = int(match[1])
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            try:
                conn.request("GET", "/minio/health/ready")
                require(conn.getresponse().status == 200, "MinIO readiness failed.")
            finally:
                conn.close()
            yield port, proc
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except sp.TimeoutExpired:
                    proc.kill()


def items():
    rows = json.loads(run("op", "item", "list", "--vault", "Aether", "--include-archive", "--format=json"))
    found = {}
    for row in rows:
        name = row["title"].strip().casefold()
        if name in (*BUCKETS, ADMIN):
            require(name == row["title"] and name not in found and row["id"]
                    and row.get("state", "ACTIVE") == "ACTIVE", "Ambiguous or archived Aether item " + name)
            found[name] = row["id"]
    return found


def read(item, field):
    value = run("op", "read", "--no-newline", f"op://Aether/{item}/{field}")
    require(value and value.strip() == value, "Check the required 1Password fields.")
    return value


def policy(bucket):
    arn = "arn:aws:s3:::" + bucket
    return {"Version": "2012-10-17", "Statement": [
        {"Effect": "Allow", "Resource": [arn],
         "Action": ["s3:ListBucket", "s3:GetBucketLocation", "s3:ListBucketMultipartUploads"]},
        {"Effect": "Allow", "Resource": [arn + "/*"],
         "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject",
                    "s3:AbortMultipartUpload", "s3:ListMultipartUploadParts"]}]}


def aws(link, keys, action, bucket=None, expected_error=None):
    port, proc = link
    require(proc.poll() is None, "MinIO tunnel closed.")
    env = dict(PATH=os.environ["PATH"], AWS_DEFAULT_REGION="us-east-1", AWS_EC2_METADATA_DISABLED="true",
               AWS_CONFIG_FILE=os.devnull, AWS_SHARED_CREDENTIALS_FILE=os.devnull, AWS_PAGER="",
               AWS_ACCESS_KEY_ID=keys[0], AWS_SECRET_ACCESS_KEY=keys[1])
    args = ["--bucket", bucket] if bucket else []
    return run("aws", "--endpoint-url", f"http://127.0.0.1:{port}", "--output", "json",
               "s3api", action, *args, env=env, expected_error=expected_error)


def check_note(name, item):
    require(item["title"] == name and item["category"] == "SECURE_NOTE" and TAG in item.get("tags", [])
            and sorted(f["label"] for f in item["fields"] if f["type"] == "CONCEALED") == sorted(FIELDS),
            "Require a matching, tagged 1Password Secure Note with three concealed fields.")


def saved_keys(name, item_id):
    check_note(name, json.loads(run("op", "item", "get", item_id, "--vault", "Aether", "--format=json")))
    keys = tuple(read(item_id, f) for f in FIELDS)
    require(re.fullmatch(r"[a-zA-Z0-9_-]{64}", keys[2]), "Unexpected repository password format.")
    return keys


def save_item(name, values, dry_run=False):
    item = {"title": name, "category": "SECURE_NOTE", "tags": [TAG], "fields": [
        {"label": k, "type": "CONCEALED", "value": v} for k, v in zip(FIELDS, values)]}
    flags = ["--dry-run"] if dry_run else []
    saved = json.loads(run("op", "item", "create", "--vault", "Aether", "--format=json",
                           *flags, "-", data=json.dumps(item)))
    check_note(name, saved)
    if not dry_run:
        require(saved["id"] and tuple(read(saved["id"], f) for f in FIELDS) == values,
                "Item verification failed. Preserve the existing key and inspect Aether.")


def check_scope(link, name, keys, buckets):
    print("Checking scoped access", name, flush=True)
    aws(link, keys, "get-bucket-location", name)
    aws(link, keys, "head-bucket", name)
    aws(link, keys, "get-bucket-policy", name, "AccessDenied")
    for other in buckets:
        if other != name:
            aws(link, keys, "head-bucket", other, "403")


def create(link, admin):
    port, proc = link
    found = items()
    buckets = {row["Name"] for row in json.loads(aws(link, admin, "list-buckets"))["Buckets"]}
    existing = buckets.intersection(BUCKETS)
    require("watchtower-media" in buckets and existing == set(found).intersection(BUCKETS),
            "Check the store identity and unmatched buckets or items. No existing resources will be overwritten.")
    for name in sorted(existing):
        # Only resume pairs created here, never adopt an arbitrary bucket or rotate a key.
        keys = saved_keys(name, found[name])
        require(keys[0] != admin[0] and keys[1] != admin[1], "Unexpected backup credentials.")
        aws(link, admin, "get-bucket-policy", name, "NoSuchBucketPolicy")
        check_scope(link, name, keys, buckets)
        print("Keeping existing private bucket and Aether item", name)
    if len(existing) == len(BUCKETS):
        return

    with tempfile.TemporaryDirectory() as home:
        env = dict(PATH=os.environ["PATH"], HOME=home)

        def mc(*args, data=None):
            require(proc.poll() is None, "MinIO tunnel closed.")
            return run("mc", "--config-dir", home, "--json", *args, env=env, data=data)

        print("Checking mc flags and previewing the 1Password template.", flush=True)
        help_text = run("mc", "--config-dir", home, "admin", "accesskey", "create", "--help", env=env)
        require(all(flag in help_text.split() for flag in ("--name", "--policy")),
                "Install a MinIO mc client with named, policy-scoped access keys.")
        pending = [n for n in BUCKETS if n not in existing]
        for name in pending:
            save_item(name, ("previewAccess", "previewSecret", "previewPassword"), dry_run=True)
        if all(re.fullmatch(r"[a-zA-Z0-9._-]+", v) for v in admin):
            env["MC_HOST_store"] = f"http://{admin[0]}:{admin[1]}@127.0.0.1:{port}"
        else:
            # mc parses ':' as a session-token separator and does not URL-decode it.
            # Import into the private temporary config instead. Never echo the response.
            mc("alias", "import", "store", data=json.dumps({
                "url": f"http://127.0.0.1:{port}", "accessKey": admin[0], "secretKey": admin[1],
                "api": "S3v4", "path": "on"}))

        for name in pending:
            require(name not in items(), "Item already present " + name)
            print("Creating private bucket and scoped access key", name, flush=True)
            path = Path(home) / (name + ".json")
            path.write_text(json.dumps(policy(name)))
            mc("mb", "store/" + name)
            aws(link, admin, "get-bucket-policy", name, "NoSuchBucketPolicy")
            result = json.loads(mc("admin", "accesskey", "create", "store/",
                                   "--name", name, "--policy", str(path)))
            require(result.get("status") == "success" and result.get("accessKey")
                    and result.get("secretKey") and result["accessKey"] != admin[0] and result["secretKey"] != admin[1],
                    "Cannot confirm generated access key. Inspect MinIO before retrying.")
            values = (result["accessKey"], result["secretKey"], secrets.token_urlsafe(48))
            print("Saving new Aether item", name, flush=True)
            require(name not in items(), "Item appeared during setup. Inspect MinIO and Aether.")
            save_item(name, values)
            buckets.add(name)
            check_scope(link, name, values, buckets)


def verify(link):
    found = items()
    require(all(n in found for n in BUCKETS), "All scoped Aether items must exist for --check.")
    pairs = [saved_keys(n, found[n]) for n in BUCKETS]
    require(all(len(set(column)) == len(pairs) for column in zip(*pairs)),
            "The backup credentials must be independent.")
    for name, keys in zip(BUCKETS, pairs):
        check_scope(link, name, keys, (*BUCKETS, "watchtower-media"))
    print("All scoped keys work. Cross-bucket and media bucket HEAD requests were denied.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--create", action="store_true")
    args = parser.parse_args()
    pod = storage()
    admin = None
    if args.create and not set(BUCKETS).issubset(found := items()):
        require(ADMIN in found, "Require a unique watchtower-minio item.")
        require("RELEASE." in run("mc", "--version"), "Install the MinIO mc client first.")
        admin = tuple(read(found[ADMIN], f) for f in ("username", "password"))
    with tunnel(pod) as link:
        if admin:
            create(link, admin)
        verify(link)


if __name__ == "__main__":
    try:
        main()
    except (Exception, KeyboardInterrupt) as exc:
        sys.exit("STOP " + type(exc).__name__ + ". Check MinIO and 1Password before retrying.")
