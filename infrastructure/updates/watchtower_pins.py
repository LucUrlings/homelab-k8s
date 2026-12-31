"""Narrow, offline edits to the two Watchtower OCI pins."""

import re


_SHA = r"[0-9a-f]{40}"
_DIGEST = r"sha256:[0-9a-f]{64}"
# Match the supported Application layout, never arbitrary keys in Helm values.
# The variable sections are indented blocks. They cannot introduce another
# source, an image override, Helm parameters or a second sync policy.
_APPLICATION = re.compile(rf"""apiVersion: argoproj\.io/v1alpha1
kind: Application
metadata:
  name: watchtower
  namespace: argocd
spec:
  project: default
  sources:
    # 0\.0\.0-main\.(?P<app_number>[1-9][0-9]*)\.(?P<app_attempt>[1-9][0-9]*) from Sublevate/Watchtower (?P<app_sha>{_SHA})\. [^\n]+
    - repoURL: oci://ghcr\.io/sublevate/charts/watchtower
      targetRevision: "(?P<chart>{_DIGEST})"
      path: \.
      helm:
        releaseName: watchtower
        valuesObject:
          standalone:
            enabled: false
          imagePullSecrets:
            - name: ghcr-pull
          images:
            # Promoted from (?P<origin>the same commit as the chart|Sublevate/Watchtower (?P<sha>{_SHA})), run (?P<compliance_run>[1-9][0-9]*)\.
            compliance:
              ref: ghcr\.io/sublevate/watchtower-ebay-compliance@(?P<compliance>{_DIGEST})
          ebay:
(?:            [^\n]*\n)+          components:
(?:            [^\n]*\n)+    - repoURL: https://github\.com/LucUrlings/homelab-k8s\.git
      targetRevision: main
      path: applications/watchtower
      directory:
(?:        [^\n]*\n)+  destination:
    server: https://kubernetes\.default\.svc
    namespace: watchtower
  syncPolicy:
(?:    #[^\n]*\n)*    retry:
      limit: 0
    automated:
      enabled: false
      prune: false
      selfHeal: false
      allowEmpty: false
    syncOptions:
      - CreateNamespace=true
      - ServerSideApply=true
    managedNamespaceMetadata:
      labels:
        pod-security\.kubernetes\.io/enforce: restricted\n?""")


def _match(text):
    normalized = text.replace("\r\n", "\n")
    match = _APPLICATION.fullmatch(normalized)
    if (not match or re.search(r"[\r\x85\u2028\u2029]", normalized)
            or ("\r\n" in text and normalized.replace("\n", "\r\n") != text)):
        raise ValueError("Unexpected Watchtower Application, source, images or sync policy")
    adverts = [line for line in normalized.splitlines() if "worker-adverts:" in line]
    if adverts and adverts != ["            worker-adverts: {enabled: false, nodeSelector: *ryzen}"]:
        raise ValueError("Review unexpected Adverts role settings")
    return match


def read_pins(text):
    match = _match(text)
    return dict(chart=match["chart"], app_sha=match["app_sha"],
                app_number=int(match["app_number"]), app_attempt=int(match["app_attempt"]),
                compliance=match["compliance"], compliance_run=int(match["compliance_run"]))


def _validate(run, application=False):
    numbers = ("id", "run_number", "run_attempt") if application else ("id",)
    fields = {"head_sha": _SHA, "image": _DIGEST}
    if application:
        fields["chart"] = _DIGEST
    if (not isinstance(run, dict)
            or any(type(run.get(k)) is not int or run[k] < 1 for k in numbers)
            or any(not isinstance(run.get(k), str) or not re.fullmatch(pattern, run[k])
                   for k, pattern in fields.items())):
        raise ValueError("Invalid Watchtower publication")


def update_pins(text, app, compliance):
    _validate(app, application=True)
    match = _match(text)
    before = (int(match["app_number"]), int(match["app_attempt"]))
    after = (app["run_number"], app["run_attempt"])
    if after < before or (after == before and app["head_sha"] != match["app_sha"]):
        raise ValueError("Older or inconsistent Watchtower chart version")
    if (after == before) != (app["chart"] == match["chart"]):
        raise ValueError("Inconsistent Watchtower chart digest")

    edits = dict(app_number=str(after[0]), app_attempt=str(after[1]),
                 app_sha=app["head_sha"], chart=app["chart"])
    # Resolve the original relative comment *before* moving the chart pin.
    origin = match["sha"] or match["app_sha"]
    if compliance is not None:
        _validate(compliance)
        old_run = int(match["compliance_run"])
        if (compliance["id"] < old_run
                or (compliance["id"] == old_run and compliance["head_sha"] != origin)):
            raise ValueError("Older or inconsistent compliance publication")
        origin = compliance["head_sha"]
        edits.update(compliance_run=str(compliance["id"]), compliance=compliance["image"])
    if origin != app["head_sha"] or any(
        key in edits and edits[key] != match[key] for key in ("compliance", "compliance_run")
    ):
        edits["origin"] = f"Sublevate/Watchtower {origin}"

    result = match[0]
    for key in sorted(edits, key=match.start, reverse=True):
        result = result[:match.start(key)] + edits[key] + result[match.end(key):]
    return result.replace("\n", "\r\n") if "\r\n" in text else result
