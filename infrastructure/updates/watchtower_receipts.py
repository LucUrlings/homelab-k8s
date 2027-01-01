"""Verify one complete Watchtower publication without exposing private job logs."""

import re


PROMOTE = {
    "app": "Promote application",
    "compliance": "compliance / Promote eBay compliance",
    "chart": "Publish Helm chart",
}
_PACKAGES = {
    "app": "ghcr.io/sublevate/watchtower",
    "compliance": "ghcr.io/sublevate/watchtower-ebay-compliance",
}
_BUILD = ("Resolve package name", "Generate OCI metadata", "Build and push by digest",
          "Scan platform image", "Save platform digest", "Upload platform digest")
_ASSEMBLE = ("Resolve package name", "Download platform digests", "Assemble temporary candidate")
_PUBLISH = ("Resolve package name", "Generate image metadata", "Promote scanned digest", "Publish summary")
_REQUIRED = {
    "Validate release and Compose": ("Validate Compose files", "Validate Helm chart and worker roles"),
    "Validate backend": ("Restore dependencies", "Build", "Test", "Audit NuGet dependencies"),
    "Validate backend formatting": ("Restore dependencies", "Verify formatting"),
    "Validate retained benchmarks": ("Restore dependencies", "Build and verify formatting",
                                     "Validate retained artifacts"),
    "Validate frontend": ("Verify repository formatting", "Type-check, lint, test, and build"),
    "Build application (amd64)": _BUILD,
    "Build application (arm64)": _BUILD,
    "Assemble and smoke-test application": _ASSEMBLE + (
        "Start scanned production stack", "Verify scanned production stack", "Stop production stack"),
    PROMOTE["app"]: _PUBLISH,
    "compliance / Validate compliance application": (
        "Start disposable test database", "Restore dependencies", "Build and test", "Verify formatting",
        "Audit NuGet dependencies", "Stop disposable test database"),
    "compliance / Build eBay compliance (amd64)": _BUILD,
    "compliance / Build eBay compliance (arm64)": _BUILD,
    "compliance / Assemble and smoke-test eBay compliance": _ASSEMBLE + (
        "Start isolated dependencies and roles", "Verify isolated runtime path", "Stop isolated runtime"),
    PROMOTE["compliance"]: _PUBLISH,
    PROMOTE["chart"]: ("Publish and verify Helm chart",),
}
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
_TIME = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z ")
_PUSH = re.compile(r"^#\d+ (?:\[internal\]|\d+(?:\.\d+)?) pushing ")
_FIELD = re.compile(r"^(?:MANIFEST_DIGEST|DIGEST|PACKAGE|[A-Z_]*IMAGE|Pushed|Pulled|Digest):")


def _check(condition):
    if not condition:
        raise ValueError("Missing or inconsistent Watchtower publication evidence.")


def _successful(item):
    return item["status"] == "completed" and item["conclusion"] == "success"


def receipt_jobs(run, jobs):
    """Check all gates before selecting the three job IDs whose logs are needed."""
    try:
        _check(_successful(run) and run["event"] == "push" and run["head_branch"] == "main")
        _check(all(type(run[k]) is int and run[k] > 0 for k in ("id", "run_attempt", "run_number")))
        _check(re.fullmatch(r"[a-f0-9]{40}", run["head_sha"]))
        by_name = {job["name"]: job["id"] for job in jobs}
        _check(by_name.keys() == _REQUIRED.keys() and len(set(by_name.values())) == len(jobs))
        for job in jobs:
            _check(_successful(job) and type(job["id"]) is int and job["id"] > 0)
            _check(type(job["run_id"]) is int and job["run_id"] == run["id"]
                   and type(job["run_attempt"]) is int and job["run_attempt"] == run["run_attempt"]
                   and job["head_sha"] == run["head_sha"])
            # Successful jobs can still have skipped steps. Verify each required
            # step exactly once, in producer order, allowing unrelated setup and cleanup.
            required = _REQUIRED[job["name"]]
            steps = [step for step in job["steps"] if step["name"] in required]
            _check(tuple(step["name"] for step in steps) == required and all(map(_successful, steps)))
        return {kind: by_name[name] for kind, name in PROMOTE.items()}
    except (AttributeError, KeyError, TypeError):
        raise ValueError("Malformed Watchtower job metadata.") from None


def _records(log):
    # Ignore echoed commands, Docker metadata JSON, and temporary platform digests.
    records = []
    for raw in log.splitlines():
        line = _TIME.sub("", raw).strip()
        if _FIELD.match(line) or _PUSH.match(line):
            _check(_TIME.match(raw))
            records.append(_PUSH.sub("", line))
    return records


def _image(run, package, log):
    records = _records(log)
    digest = records[0].removeprefix("MANIFEST_DIGEST: ")
    _check(_DIGEST.fullmatch(digest))
    _check(records[:3] == [f"MANIFEST_DIGEST: {digest}", f"PACKAGE: {package}", package])
    # Buildx can push the two tags concurrently.
    _check(set(records[3:5]) == {f"{digest} to {package}:sha-{run['head_sha']}",
                                 f"{digest} to {package}:latest"})
    _check(records[5:] == [f"DIGEST: {digest}", f"PACKAGE: {package}"])
    return digest


def verify_receipt(run, jobs, logs):
    """Return chart, application and compliance digests for a single main push."""
    receipt_jobs(run, jobs)
    try:
        _check(logs.keys() == PROMOTE.keys())
        app = _image(run, _PACKAGES["app"], logs["app"])
        compliance = _image(run, _PACKAGES["compliance"], logs["compliance"])
        version = f"0.0.0-main.{run['run_number']}.{run['run_attempt']}"
        ref = f"ghcr.io/sublevate/charts/watchtower:{version}"
        # The reviewed package script embeds these exact refs in values.yaml.
        records = _records(logs["chart"])
        chart = records[-1].removeprefix("Digest: ")
        _check(_DIGEST.fullmatch(chart) and len({app, compliance, chart}) == 3)
        _check(records == [
            f"APP_IMAGE: {_PACKAGES['app']}@{app}",
            f"COMPLIANCE_IMAGE: {_PACKAGES['compliance']}@{compliance}",
            f"Pushed: {ref}", f"Digest: {chart}", f"Pulled: {ref}", f"Digest: {chart}",
        ])
        return chart, app, compliance
    except (AttributeError, IndexError, KeyError, TypeError):
        raise ValueError("Malformed Watchtower publication evidence.") from None
