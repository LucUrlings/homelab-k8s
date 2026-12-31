"""Propose the Watchtower OCI release, never deploy it. Run from the repository root."""
import argparse
import difflib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from watchtower_pins import read_pins, update_pins
from watchtower_receipts import PROMOTE, verify_receipt

APP = Path("clusters/aether/watchtower.yaml")
REPO = "Sublevate/Watchtower"
WORKFLOW = {"app": "publish-container.yml", "compliance": "publish-ebay-compliance.yml"}
# Reviewed producer definitions. These bind the chart's embedded image, version,
# and source SHA to the successful run without trusting a mutable registry tag.
PRODUCERS = {
    ".github/workflows/publish-container.yml": "ac916757202789433b0cf14fb20963b819da7224",
    ".github/workflows/publish-ebay-compliance.yml": "f726dc70da1f738d1a863e9c5ea87268256a7b8b",
    "scripts/package-chart.sh": "5031a20b24c8a40495c933a4ec1d823ecce1af55",
}
# Mirror the compliance producer's main push filters. This job is not published
# on every application commit.
COMPLIANCE_PATHS = (
    ".dockerignore", "global.json", "backend/Directory.Build.props",
    "backend/Watchtower.Application/", "backend/Watchtower.EbayIdentity/",
    "backend/Watchtower.EbayCompliance/", "backend/Watchtower.EbayCompliance.Tests/",
    "docker/compose.build.yml", "docker/compose.server.yml", "docker/compose.ci.yml",
    ".github/workflows/publish-ebay-compliance.yml",
)


def check(test, reason):
    if not test:
        raise ValueError(reason)


def api(path, *, log=False):
    """Fixed upstream. Neither private log contents nor CLI errors go to Actions."""
    args = ["gh", "api", "--hostname", "github.com", f"repos/{REPO}/{path}"]
    if log:
        args.append("--allow-escape-sequences")
    p = subprocess.run(args, capture_output=True, timeout=60)
    if log and p.returncode and b"unknown flag: --allow-escape-sequences" in p.stderr:
        p = subprocess.run(args[:-1], capture_output=True, timeout=60)
    check(p.returncode == 0, "Upstream read failed. Check Actions/Contents read access and log retention.")
    return p.stdout.decode("utf-8-sig") if log else json.loads(p.stdout)


def valid_sha(value):
    return isinstance(value, str) and re.fullmatch("[a-f0-9]{40}", value)


def successful(run):
    return run["status"] == "completed" and run["conclusion"] == "success"


def runs(kind):
    workflow = WORKFLOW[kind]
    result = api(f"actions/workflows/{workflow}/runs?branch=main&event=push&per_page=100")
    for run in sorted(result["workflow_runs"], key=lambda r: r["run_number"], reverse=True):
        check(run["head_branch"] == "main" and run["event"] == "push"
              and run["path"] == f".github/workflows/{workflow}"
              and run["head_repository"]["full_name"] == run["repository"]["full_name"] == REPO
              and valid_sha(run["head_sha"])
              and all(type(run[k]) is int and run[k] > 0 for k in ("id", "run_number", "run_attempt")),
              "Unexpected workflow identity or run metadata.")
        yield run


def changes(base, head):
    """Return first page of files if base is an ancestor, else None."""
    if base == head:
        return []
    diff = api(f"compare/{base}...{head}?per_page=1")
    if diff["status"] != "ahead" or diff["merge_base_commit"]["sha"] != base:
        return None
    return diff["files"]


def companion(app):
    for run in runs("compliance"):
        between = changes(run["head_sha"], app["head_sha"])
        if between is None:  # Published later than this app, or on another history.
            continue
        check(successful(run), "Applicable eBay compliance publication has not succeeded.")
        check(len(between) < 300, "Compliance comparison may be truncated.")
        for item in between:
            for filename in (item["filename"], item.get("previous_filename", "")):
                check(not any(filename.startswith(p) if p.endswith("/") else filename == p
                              for p in COMPLIANCE_PATHS),
                      "Compliance inputs changed without a matching successful publication.")
        return run
    raise ValueError("No matching compliance publication in the run history.")


def receipt(kind, run):
    path = f"actions/runs/{run['id']}"
    data = api(f"{path}/attempts/{run['run_attempt']}/jobs?per_page=100")
    jobs = data["jobs"]
    check(len(jobs) == data["total_count"], "Incomplete job list.")
    promote = [job for job in jobs if job["name"] == PROMOTE[kind]]
    check(len(promote) == 1 and type(promote[0]["id"]) is int, "Missing or ambiguous promotion job.")
    log = api(f"actions/jobs/{promote[0]['id']}/logs", log=True)
    chart, image = verify_receipt(kind, run, jobs, log)
    current = api(path)
    check(successful(current) and all(current[k] == run[k] for k in ("head_sha", "run_attempt", "id")),
          "Publication changed during verification.")
    return dict(run, chart=chart, image=image)


def proposal(text, required):
    check(valid_sha(required), "WATCHTOWER_REQUIRED_COMMIT must be a full lowercase merge SHA.")
    old = read_pins(text)
    app = next((r for r in runs("app") if successful(r)), None)
    check(app, "No successful main push in the recent run history.")
    head = app["head_sha"]
    if changes(required, head) is None:
        print("Waiting for a successful main publication containing the required commit.")
        return text, {}
    main_sha = api("git/ref/heads/main")["object"]["sha"]
    check(valid_sha(main_sha) and changes(head, main_sha) is not None,
          "Publication is no longer on main.")
    check(changes(old["app_sha"], head) is not None, "Refusing an application rollback or divergent history.")
    check((app["run_number"], app["run_attempt"]) >= (old["app_number"], old["app_attempt"]),
          "Only an older publication was found.")
    # Verify both the candidate and the path-filtered compliance producer.
    compliance = companion(app)
    for path, expected in PRODUCERS.items():
        revision = compliance["head_sha"] if path.endswith(WORKFLOW["compliance"]) else head
        check(api(f"contents/{path}?ref={revision}")["sha"] == expected,
              f"Review upstream changes to {path} before trusting a new release.")
    app = receipt("app", app)
    compliance = receipt("compliance", compliance)
    updated = update_pins(text, app, compliance)
    return updated, {
        "version": f"0.0.0-main.{app['run_number']}.{app['run_attempt']}",
        "commit": head, "run": str(app["id"]), "chart": app["chart"], "image": app["image"],
        "compliance_run": str(compliance["id"]), "compliance": compliance["image"],
        "compliance_commit": compliance["head_sha"], "previous": old["app_sha"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="Update the Application file only")
    parser.add_argument("--output", type=Path, help="GitHub output file")
    args = parser.parse_args()
    required = os.environ.get("WATCHTOWER_REQUIRED_COMMIT", "")
    if not required:
        print("Waiting for WATCHTOWER_REQUIRED_COMMIT. No update requested.")
        return
    original = APP.read_bytes().decode()
    updated, details = proposal(original, required)
    if not details:
        return
    for name, value in details.items():
        check(re.fullmatch(r"[a-z0-9.:-]+", value), "Unexpected output value.")
        print(f"{name}={value}")
    if updated == original:
        print("Already pinned.")
        return
    if not args.write:
        print("".join(difflib.unified_diff(original.splitlines(True), updated.splitlines(True),
                                           str(APP), str(APP))), end="")
        return
    APP.write_bytes(updated.encode())
    if args.output:
        with args.output.open("a") as out:
            for name, value in details.items():
                print(f"{name}={value}", file=out)
            print("changed=true", file=out)


if __name__ == "__main__":
    try:
        main()
    except (KeyError, TypeError, OSError, subprocess.SubprocessError, json.JSONDecodeError, UnicodeError):
        sys.exit("Unable to verify upstream data. Check gh, network and permissions.")
    except ValueError as exc:
        sys.exit(f"Watchtower update blocked. {exc}")
