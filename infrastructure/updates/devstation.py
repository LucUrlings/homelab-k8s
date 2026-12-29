"""Propose the chart and image from one verified upstream publication."""

import argparse
import difflib
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

APP = Path("clusters/aether/agent-devstation.yaml")
REPO = "Sublevate/agent-devstation"
WORKFLOW = ".github/workflows/publish-nightly.yml"
GITHUB = f"https://api.github.com/repos/{REPO}"
IMAGE = f"ghcr.io/{REPO.lower()}"
REGISTRY = f"https://ghcr.io/v2/{REPO.lower()}"
RUN_KEY = "io.github.sublevate.agent-devstation.publish-run-number"
INDEX = "application/vnd.oci.image.index.v1+json"
MANIFEST = "application/vnd.oci.image.manifest.v1+json"
REV = r"[0-9a-f]{40}"
DIGEST = r"sha256:[0-9a-f]{64}"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def fetch(url, headers=""):
    # Public endpoints only. Never send the homelab token to another repository.
    return subprocess.check_output(
        ["curl", "-q", "-fsSL", "--proto", "=https", "--retry", "2",
         "--max-time", "60", "--max-filesize", "8388608", "-H", "@-", url],
        input=headers.encode(),
    )


def latest():
    runs = json.loads(fetch(
        f"{GITHUB}/actions/workflows/publish-nightly.yml/runs"
        "?branch=main&status=success&per_page=30"
    ))["workflow_runs"]
    eligible = [r for r in runs if r["head_branch"] == "main"
                and r["status"] == "completed" and r["conclusion"] == "success"
                and r["event"] in ("push", "workflow_dispatch", "schedule")
                and r["path"] == WORKFLOW and r["head_repository"]["full_name"] == REPO]
    require(eligible, "No successful main publication")
    run = max(eligible, key=lambda r: r["run_number"])
    require(re.fullmatch(REV, run["head_sha"]) and all(
        type(run[k]) is int and run[k] > 0 for k in ("id", "run_number", "run_attempt")
    ), "Invalid workflow run")
    return run


def check_jobs(run):
    # A superseded publish can exit successfully with the signing job skipped.
    jobs = json.loads(fetch(
        f"{GITHUB}/actions/runs/{run['id']}/jobs?filter=latest&per_page=100"
    ))["jobs"]
    for name in ("manifest", "sign"):
        matched = [j for j in jobs if j["name"] == name]
        require(len(matched) == 1 and matched[0]["conclusion"] == "success"
                and matched[0]["head_sha"] == run["head_sha"]
                and matched[0]["run_id"] == run["id"],
                f"Missing or unsuccessful {name} job")


def sha(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def registry():
    token = json.loads(fetch(
        f"https://ghcr.io/token?service=ghcr.io&scope=repository:{REPO.lower()}:pull"
    ))["token"]
    require(token and not re.search(r"\s", token), "Invalid registry token")

    def get(ref, kind="manifests"):
        accept = f"Accept: {INDEX}, {MANIFEST}\n" if kind == "manifests" else ""
        if not ref.startswith("nightly-"):
            require(re.fullmatch(DIGEST, ref), "Invalid OCI descriptor")
        raw = fetch(f"{REGISTRY}/{kind}/{ref}", f"Authorization: Bearer {token}\n{accept}")
        digest = sha(raw)
        if ref.startswith("sha256:"):
            require(ref == digest, "Registry bytes differ from the requested digest")
        return digest, json.loads(raw)

    return get


def verify_signature(revision, digest):
    subprocess.run([
        "cosign", "verify",
        "--certificate-identity", f"https://github.com/{REPO}/{WORKFLOW}@refs/heads/main",
        "--certificate-oidc-issuer", "https://token.actions.githubusercontent.com",
        "--certificate-github-workflow-sha", revision,
        f"{IMAGE}@{digest}",
    ], check=True, stdout=subprocess.DEVNULL)


def verify_platforms(index, revision, get):
    linux = [m for m in index["manifests"] if m.get("platform", {}).get("os") == "linux"
             and m["platform"].get("architecture") in ("amd64", "arm64")]
    require(sorted(m["platform"]["architecture"] for m in linux) == ["amd64", "arm64"],
            "Expected one linux/amd64 and one linux/arm64 manifest")
    for desc in linux:
        arch = desc["platform"]["architecture"]
        _, manifest = get(desc["digest"])
        _, config = get(manifest["config"]["digest"], "blobs")
        require(config["os"] == "linux" and config["architecture"] == arch,
                f"Unexpected platform in {arch} config")
        revisions = [s for s in config["config"]["Env"] if s.startswith("DEVSTATION_REVISION=")]
        require(revisions == [f"DEVSTATION_REVISION={revision}"], f"Wrong {arch} revision")


def publication(current_digest):
    run = latest()
    check_jobs(run)
    revision = run["head_sha"]
    tag = f"nightly-{revision}"
    get = registry()
    digest, index = get(tag)
    require(index["mediaType"] == INDEX and index["annotations"][RUN_KEY] == str(run["run_number"]),
            "Commit tag does not match the successful publication number")
    verify_signature(revision, digest)
    verify_platforms(index, revision, get)
    if current_digest != digest:
        _, previous = get(current_digest)
        require(int(previous["annotations"][RUN_KEY]) <= run["run_number"],
                "Refusing to roll back to an older publication")
    require(get(tag)[0] == digest, "Tag changed during verification")
    again = latest()
    require((again["id"], again["run_attempt"]) == (run["id"], run["run_attempt"]),
            "A different publication became current during verification")
    final = json.loads(fetch(f"{GITHUB}/actions/runs/{run['id']}"))
    require(final["status"] == "completed" and final["conclusion"] == "success"
            and final["head_sha"] == revision and final["run_attempt"] == run["run_attempt"],
            "Publication was retried during verification")
    print(f"Verified run {run['run_number']} ({run['id']}), linux/amd64 and linux/arm64")
    print(f"{revision}  {IMAGE}@{digest}")
    return revision, digest, run["id"]


def parse(text):
    return json.loads(subprocess.check_output(["yq", "-o=json", ".", "-"], input=text, text=True))


def propose(original):
    app = parse(original)
    spec = app["spec"]
    source = spec["sources"][0]
    image = source["helm"]["valuesObject"]["image"]
    require(app["kind"] == "Application" and app["metadata"]["name"] == "agent-devstation"
            and source["repoURL"] == f"https://github.com/{REPO}.git"
            and source["path"] == "charts/agent-devstation" and image["repository"] == IMAGE
            and spec["syncPolicy"]["automated"]["enabled"] is False,
            "Unexpected Devstation source, image or sync policy")
    old_rev, old_digest = source["targetRevision"], image["digest"]
    require(re.fullmatch(REV, old_rev) and re.fullmatch(DIGEST, old_digest),
            "Expected a full SHA and a pinned index")
    revision, digest, run_id = publication(old_digest)
    source["targetRevision"], image["digest"] = revision, digest
    # Keep comments, ordering, quoting, other Helm values and the second source intact.
    result = original.replace(old_rev, revision, 1).replace(old_digest, digest, 1)
    require(parse(result) == app, "Could not change just the first source pins")
    return result, revision, digest, run_id


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="update the working copy")
    parser.add_argument("--output", type=Path, help="GitHub Actions output file")
    args = parser.parse_args()
    original = APP.read_bytes().decode()
    result, revision, digest, run_id = propose(original)
    if original == result:
        print("Already current. No PR needed.")
        return
    print("".join(difflib.unified_diff(original.splitlines(True), result.splitlines(True),
                                       f"a/{APP}", f"b/{APP}")), end="")
    if args.write:
        APP.write_bytes(result.encode())
        if args.output:
            with args.output.open("a") as out:
                print(f"revision={revision}\ndigest={digest}\nrun={run_id}\nchanged=true", file=out)
    else:
        print("Dry run. No files written.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, TypeError, IndexError, OSError, subprocess.CalledProcessError) as error:
        sys.exit(f"Devstation update blocked: {error}")
