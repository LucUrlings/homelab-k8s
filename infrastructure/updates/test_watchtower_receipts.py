"""Offline publication checks for the combined workflow, using synthetic data only."""

import unittest
from unittest.mock import patch

import watchtower_receipts as receipts


SHA = "a" * 40
IMAGE = "sha256:" + "b" * 64
CHART = "sha256:" + "c" * 64
COMPLIANCE = "sha256:" + "d" * 64
RUN = dict(id=202, head_sha=SHA, run_number=75, run_attempt=2, event="push", head_branch="main",
           status="completed", conclusion="success")
TIME = "2026-01-01T00:00:00.1234567Z "
APP = "ghcr.io/sublevate/watchtower"
EBAY = APP + "-ebay-compliance"


def fixture(run=RUN):
    success = dict(status="completed", conclusion="success")
    jobs = [
        dict(name=name, id=i, run_id=run["id"], run_attempt=run["run_attempt"],
             head_sha=run["head_sha"], **success, steps=[dict(name=s, **success) for s in steps])
        for i, (name, steps) in enumerate(receipts._REQUIRED.items(), 1)
    ]

    def stamp(lines):
        return "".join(TIME + row + "\r\n" for row in lines)

    def image_log(package, digest):
        return stamp([
            f"  MANIFEST_DIGEST: {digest}", f"  PACKAGE: {package}",
            f"#1 [internal] pushing {package}",
            f"#1 0.1 copying {CHART} from {package}@{digest}",
            f"#1 0.2 pushing {digest} to {package}:latest",
            f"#1 0.3 pushing {digest} to {package}:sha-{run['head_sha']}",
            f"  DIGEST: {digest}", f"  PACKAGE: {package}",
        ])

    ref = f"ghcr.io/sublevate/charts/watchtower:0.0.0-main.{run['run_number']}.{run['run_attempt']}"
    return jobs, dict(app=image_log(APP, IMAGE), compliance=image_log(EBAY, COMPLIANCE),
                      chart=stamp(['bash scripts/package-chart.sh "$version" "$APP_IMAGE" "$COMPLIANCE_IMAGE"',
                                   f"  APP_IMAGE: {APP}@{IMAGE}", f"  COMPLIANCE_IMAGE: {EBAY}@{COMPLIANCE}",
                                   f"Pushed: {ref}", f"Digest: {CHART}", f"Pulled: {ref}", f"Digest: {CHART}"]))


class ReceiptTest(unittest.TestCase):
    def setUp(self):
        self.jobs, self.logs = fixture()

    def test_select_successful_publication(self):
        self.assertEqual(len(self.jobs), 15)
        self.assertEqual(receipts.receipt_jobs(RUN, self.jobs[::-1]),
                         {"app": 9, "compliance": 14, "chart": 15})
        for kind in ("app", "compliance"):
            rows = self.logs[kind].splitlines(keepends=True)
            rows[4], rows[5] = rows[5], rows[4]
            self.logs[kind] = "".join(rows)
        self.assertEqual(receipts.verify_receipt(RUN, self.jobs[::-1], self.logs),
                         (CHART, IMAGE, COMPLIANCE))

    def test_reject_incomplete_or_wrong_run(self):
        for change in (dict(status="in_progress"), dict(conclusion="failure"), dict(event="workflow_dispatch"),
                       dict(head_branch="dev"), dict(id=0), dict(run_number=True), dict(run_attempt=0),
                       dict(head_sha=SHA[:-1])):
            with self.subTest(change=change), self.assertRaises(ValueError):
                receipts.receipt_jobs({**RUN, **change}, self.jobs)

    def test_reject_inconsistent_jobs_before_reading_logs(self):
        for change in (dict(run_attempt=1), dict(run_id=13), dict(head_sha="d" * 40), dict(id=True),
                       dict(id=self.jobs[0]["id"]), dict(conclusion="failure"), dict(status="queued"),
                       dict(name="Promote eBay compliance"), dict(name=self.jobs[0]["name"])):
            with self.subTest(change=change), patch.dict(self.jobs[-2], change), self.assertRaises(ValueError):
                receipts.receipt_jobs(RUN, self.jobs)
        for jobs in (self.jobs[:-1], self.jobs + [self.jobs[0]],
                     [j for j in self.jobs if "(arm64)" not in j["name"]]):
            with self.assertRaises(ValueError):
                receipts.receipt_jobs(RUN, jobs)

    def test_skip_missing_duplicate_or_reordered_checks(self):
        for job in self.jobs:
            for step in job["steps"]:
                with self.subTest(step=step["name"]), patch.dict(step, conclusion="skipped"):
                    with self.assertRaises(ValueError):
                        receipts.verify_receipt(RUN, self.jobs, self.logs)
        build = next(j for j in self.jobs if j["name"] == "compliance / Build eBay compliance (amd64)")
        steps = build["steps"]
        for invalid in ([s for s in steps if s["name"] != "Scan platform image"], steps + steps, steps[::-1]):
            with patch.dict(build, steps=invalid), self.assertRaises(ValueError):
                receipts.receipt_jobs(RUN, self.jobs)

    def reject_log(self, kind, value):
        with patch.dict(self.logs, {kind: value}), self.assertRaises(ValueError) as error:
            receipts.verify_receipt(RUN, self.jobs, self.logs)
        self.assertNotIn("private-value", str(error.exception))

    def test_reject_conflicting_image_evidence_or_absent_push(self):
        for kind, digest in (("app", IMAGE), ("compliance", COMPLIANCE)):
            log = self.logs[kind]
            for bad in (log.replace(SHA, "d" * 40), log.replace("pushing", "copying"),
                        log.replace("latest", "preview"), log.replace("watchtower", "wrong"),
                        log.replace(digest, CHART, 1), log.replace("DIGEST: " + digest, "DIGEST: private-value"),
                        log.replace("pushing " + digest, "pushing " + CHART), log + log, ""):
                self.reject_log(kind, bad)

    def test_reject_wrong_chart_publication_or_unverified_push(self):
        log = self.logs["chart"]
        for bad in (log.replace("75.2", "75.1"), log.replace("75.2", "76.2"),
                    log.replace("Digest: " + CHART, "Digest: " + IMAGE, 1),
                    log.replace("Pulled:", "Unverified:"), log.replace("charts/", "other/"),
                    log.rstrip()[:-1], log + log, ""):
            self.reject_log("chart", bad)

    def test_require_exact_chart_inputs_from_both_promotions(self):
        log = self.logs["chart"]
        for package, digest in ((APP, IMAGE), (EBAY, COMPLIANCE)):
            ref = f"{package}@{digest}"
            for replacement in ("", f"{package}:latest", package + "@private-value", f"{package}@{CHART}",
                                f"wrong@{digest}", ref + " extra", ref + "\n" + TIME + "  APP_IMAGE: " + ref):
                self.reject_log("chart", log.replace(ref, replacement))
        self.reject_log("chart", log.replace(IMAGE, COMPLIANCE))
        self.reject_log("chart", log + TIME + "  OTHER_IMAGE: private-value")
        self.reject_log("app", self.logs["compliance"])

    def test_require_exactly_three_logs(self):
        for logs in ({"app": self.logs["app"]}, dict(self.logs, extra=""), None):
            with self.assertRaises(ValueError):
                receipts.verify_receipt(RUN, self.jobs, logs)

    def test_require_distinct_digests_even_if_consistent_across_logs(self):
        for before, after in ((IMAGE, COMPLIANCE), (CHART, IMAGE)):
            logs = {key: value.replace(before, after) for key, value in self.logs.items()}
            with self.assertRaises(ValueError):
                receipts.verify_receipt(RUN, self.jobs, logs)


if __name__ == "__main__":
    unittest.main()
