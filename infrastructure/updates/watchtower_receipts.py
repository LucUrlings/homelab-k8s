"""Verify Watchtower's two main-branch publication contracts without logging job output."""

import re


PROMOTE = {
    "app": "Promote application and publish Helm chart",
    "compliance": "Promote eBay compliance",
}
_BUILD = ("Build and push by digest", "Scan platform image", "Save platform digest",
          "Upload platform digest")
_ASSEMBLE = ("Download platform digests", "Assemble temporary candidate")
_PUBLISH = ("Generate image metadata", "Promote scanned digest", "Publish summary")
_REQUIRED = {
    "app": {
        "Validate backend": ("Build", "Test", "Audit NuGet dependencies"),
        "Validate backend formatting": ("Verify formatting",),
        "Validate retained benchmarks": ("Build and verify formatting", "Validate retained artifacts"),
        "Validate frontend": ("Verify repository formatting", "Type-check, lint, test, and build"),
        "Validate release and Compose": ("Validate Compose files", "Validate Helm chart and worker roles"),
        "Build application (amd64)": _BUILD,
        "Build application (arm64)": _BUILD,
        "Assemble and smoke-test application": _ASSEMBLE + (
            "Start scanned production stack", "Verify scanned production stack"),
        PROMOTE["app"]: _PUBLISH + ("Publish and verify Helm chart",),
    },
    "compliance": {
        "Validate compliance application": ("Build and test", "Verify formatting",
                                            "Audit NuGet dependencies"),
        "Build eBay compliance (amd64)": _BUILD,
        "Build eBay compliance (arm64)": _BUILD,
        "Assemble and smoke-test eBay compliance": _ASSEMBLE + (
            "Start isolated dependencies and roles", "Verify isolated runtime path"),
        PROMOTE["compliance"]: _PUBLISH,
    },
}
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
_TIME = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z ")
_PUSH = re.compile(r"^#\d+ \d+(?:\.\d+)? pushing ")


def _check(condition):
    if not condition:
        raise ValueError("Missing or inconsistent Watchtower publication evidence.")


def _verify_jobs(kind, run, jobs):
    required = _REQUIRED[kind]
    _check(all(type(run[k]) is int and run[k] > 0 for k in ("id", "run_attempt", "run_number")))
    _check(re.fullmatch(r"[a-f0-9]{40}", run["head_sha"]))
    _check(len(jobs) == len(required) and {j["name"] for j in jobs} == set(required))
    _check(len({j["id"] for j in jobs}) == len(jobs))
    for job in jobs:
        _check(type(job["id"]) is int and job["id"] > 0)
        _check(job["run_id"] == run["id"] and job["run_attempt"] == run["run_attempt"]
               and job["head_sha"] == run["head_sha"])
        _check(job["status"] == "completed" and job["conclusion"] == "success")
        # A successful job may still have skipped an important conditional step.
        for name in required[job["name"]]:
            steps = [s for s in job["steps"] if s["name"] == name]
            _check(len(steps) == 1 and steps[0]["status"] == "completed"
                   and steps[0]["conclusion"] == "success")


def verify_receipt(kind, run, jobs, log):
    """Return (chart digest or empty string, image digest) for one promotion job."""
    try:
        _verify_jobs(kind, run, jobs)
        package = "ghcr.io/sublevate/watchtower" + ("" if kind == "app" else "-ebay-compliance")
        # Match complete runner records only. Ignore echoed shell commands, Docker
        # metadata JSON and the temporary platform digests printed while copying.
        evidence = []
        for raw in log.splitlines():
            line = _TIME.sub("", raw).strip()
            if line.startswith(("MANIFEST_DIGEST:", "DIGEST:", "Pushed:", "Pulled:", "Digest:")):
                evidence.append(line)
            elif _PUSH.match(line):
                evidence.append(_PUSH.sub("", line))
        image = evidence[0].removeprefix("MANIFEST_DIGEST: ")
        _check(_DIGEST.fullmatch(image) and evidence[0] == "MANIFEST_DIGEST: " + image)
        # Buildx may print the two concurrent tag pushes in either order.
        _check(set(evidence[1:3]) == {f"{image} to {package}:sha-{run['head_sha']}",
                                     f"{image} to {package}:latest"})
        expected = ["DIGEST: " + image]
        chart = ""
        if kind == "app":
            version = f"0.0.0-main.{run['run_number']}.{run['run_attempt']}"
            ref = f"ghcr.io/sublevate/charts/watchtower:{version}"
            chart = evidence[-1].removeprefix("Digest: ")
            _check(_DIGEST.fullmatch(chart))
            expected += ["DIGEST: " + image, "Pushed: " + ref, "Digest: " + chart,
                         "Pulled: " + ref, "Digest: " + chart]
        _check(evidence[3:] == expected)
        return chart, image
    except (AttributeError, IndexError, KeyError, TypeError):
        raise ValueError("Malformed Watchtower publication evidence.") from None
