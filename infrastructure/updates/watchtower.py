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
from watchtower_receipts import receipt_jobs, verify_receipt

APP = Path("clusters/aether/watchtower.yaml")
REPO = "Sublevate/Watchtower"
WORKFLOW = "publish-container.yml"
# Reviewed producer definitions. These bind the chart's embedded images, version,
# and source SHA to the successful run without trusting a mutable registry tag.
PRODUCERS = {
    ".github/workflows/publish-container.yml": "005cb5e91aa88215136292243e1fe8d5413cb647",
    ".github/workflows/publish-ebay-compliance.yml": "45fbcf92b3b81091ada1968be6ac5e6099b5853d",
    "scripts/package-chart.sh": "2e9538b4e95382f9cf4f15e4257044d6bf9506a9",
}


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


def runs():
    result = api(f"actions/workflows/{WORKFLOW}/runs?branch=main&event=push&per_page=100")
    for run in sorted(result["workflow_runs"], key=lambda r: r["run_number"], reverse=True):
        check(run["head_branch"] == "main" and run["event"] == "push"
              and run["path"] == f".github/workflows/{WORKFLOW}"
              and run["head_repository"]["full_name"] == run["repository"]["full_name"] == REPO
              and valid_sha(run["head_sha"])
              and all(type(run[k]) is int and run[k] > 0 for k in ("id", "run_number", "run_attempt")),
              "Unexpected workflow identity or run metadata.")
        yield run


def includes(head, base):
    if base == head:
        return True
    diff = api(f"compare/{base}...{head}?per_page=1")
    return diff["status"] == "ahead" and diff["merge_base_commit"]["sha"] == base


def receipt(run):
    path = f"actions/runs/{run['id']}"
    data = api(f"{path}/attempts/{run['run_attempt']}/jobs?per_page=100")
    jobs = data["jobs"]
    check(len(jobs) == data["total_count"], "Incomplete job list.")
    # Verify the full job set before requesting any private logs.
    ids = receipt_jobs(run, jobs)
    logs = {role: api(f"actions/jobs/{job_id}/logs", log=True) for role, job_id in ids.items()}
    chart, image, compliance = verify_receipt(run, jobs, logs)
    current = api(path)
    check(successful(current) and all(current[k] == run[k] for k in (
        "head_sha", "run_attempt", "run_number", "id", "event", "head_branch", "path"
    )), "Publication changed during verification.")
    return dict(run, chart=chart, image=image, compliance=compliance)


def proposal(text, required):
    check(valid_sha(required), "WATCHTOWER_REQUIRED_COMMIT must be a full lowercase merge SHA.")
    old = read_pins(text)
    app = next((r for r in runs() if successful(r)), None)
    check(app, "No successful main push in the recent run history.")
    head = app["head_sha"]
    if not includes(head, required):
        print("Waiting for a successful main publication containing the required commit.")
        return text, {}
    main_sha = api("git/ref/heads/main")["object"]["sha"]
    check(valid_sha(main_sha) and includes(main_sha, head),
          "Publication is no longer on main.")
    check(includes(head, old["app_sha"]), "Refusing an application rollback or divergent history.")
    check((app["run_number"], app["run_attempt"]) >= (old["app_number"], old["app_attempt"]),
          "Only an older publication was found.")
    for path, expected in PRODUCERS.items():
        check(api(f"contents/{path}?ref={head}")["sha"] == expected,
              f"Review upstream changes to {path} before trusting a new release.")
    app = receipt(app)
    updated = update_pins(text, app)
    return updated, {
        "version": f"0.0.0-main.{app['run_number']}.{app['run_attempt']}",
        "commit": head, "run": str(app["id"]), "chart": app["chart"], "image": app["image"],
        "compliance": app["compliance"], "previous": old["app_sha"],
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
