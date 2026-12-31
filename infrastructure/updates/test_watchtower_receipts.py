"""Offline Watchtower job and promotion-log checks, using synthetic data only."""

import unittest

import watchtower_receipts as receipts


SHA = "a" * 40
IMAGE = "sha256:" + "b" * 64
CHART = "sha256:" + "c" * 64
RUN = dict(id=202, head_sha=SHA, run_number=75, run_attempt=2)


def fixture(kind):
    successful = dict(status="completed", conclusion="success")
    jobs = [
        dict(name=name, id=i, run_id=202, run_attempt=2, head_sha=SHA, **successful,
             steps=[dict(name=s, **successful) for s in steps])
        for i, (name, steps) in enumerate(receipts._REQUIRED[kind].items(), 1)
    ]
    repo = "ghcr.io/sublevate/watchtower" + ("" if kind == "app" else "-ebay-compliance")
    lines = [f"  MANIFEST_DIGEST: {IMAGE}", f"#1 0.1 copying {CHART} from {repo}@{IMAGE}",
             f"#1 0.2 pushing {IMAGE} to {repo}:latest",
             f"#1 0.3 pushing {IMAGE} to {repo}:sha-{SHA}", f"  DIGEST: {IMAGE}"]
    if kind == "app":
        ref = "ghcr.io/sublevate/charts/watchtower:0.0.0-main.75.2"
        lines += [f"  DIGEST: {IMAGE}", f"Pushed: {ref}", f"Digest: {CHART}",
                  f"Pulled: {ref}", f"Digest: {CHART}"]
    return jobs, "".join("2026-01-01T00:00:00.1234567Z " + row + "\r\n" for row in lines)


class ReceiptTest(unittest.TestCase):
    def test_both_promotion_contracts(self):
        for kind, expected in (("app", CHART), ("compliance", "")):
            jobs, log = fixture(kind)
            self.assertEqual(receipts.verify_receipt(kind, RUN, jobs[::-1], log), (expected, IMAGE))

    def test_mixed_attempt_revision_run_or_duplicate_job(self):
        jobs, log = fixture("app")
        for change in (dict(run_attempt=1), dict(run_id=13), dict(head_sha="d" * 40),
                       dict(id=jobs[-1]["id"]), dict(conclusion="failure")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                receipts.verify_receipt("app", RUN, [{**jobs[0], **change}] + jobs[1:], log)
        with self.assertRaises(ValueError):
            receipts.verify_receipt("app", RUN, jobs[:-1] + [jobs[0]], log)

    def test_missing_platform_and_skipped_steps(self):
        for kind in ("app", "compliance"):
            jobs, log = fixture(kind)
            with self.assertRaises(ValueError):
                receipts.verify_receipt(kind, RUN, [j for j in jobs if "(arm64)" not in j["name"]], log)
            for job in jobs:
                for step in job["steps"]:
                    step["conclusion"] = "skipped"
                    with self.subTest(kind=kind, step=step["name"]), self.assertRaises(ValueError):
                        receipts.verify_receipt(kind, RUN, jobs, log)
                    step["conclusion"] = "success"

    def test_conflicting_image_evidence_or_absent_push(self):
        for kind in ("app", "compliance"):
            jobs, log = fixture(kind)
            for bad in (log.replace(SHA, "d" * 40), log.replace("pushing", "copying"),
                        log.replace("watchtower", "wrong"), log.replace(IMAGE, CHART, 1),
                        log.replace("DIGEST: " + IMAGE, "DIGEST: private-value"),
                        log.replace("pushing " + IMAGE, "pushing " + CHART), log + log, ""):
                with self.assertRaises(ValueError) as error:
                    receipts.verify_receipt(kind, RUN, jobs, bad)
                self.assertNotIn("private-value", str(error.exception))

    def test_wrong_chart_publication_or_unverified_push(self):
        jobs, log = fixture("app")
        for bad in (log.replace("75.2", "75.1"), log.replace("75.2", "76.2"),
                    log.replace("Digest: " + CHART, "Digest: " + IMAGE, 1),
                    log.replace("Pulled:", "Unverified:"), log.replace("charts/", "other/"),
                    log.rstrip()[:-1]):
            with self.assertRaises(ValueError):
                receipts.verify_receipt("app", RUN, jobs, bad)


if __name__ == "__main__":
    unittest.main()
