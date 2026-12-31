"""Offline release selection, gating and CLI tests. No private repository data."""

import contextlib
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import watchtower as updater
from test_watchtower_receipts import CHART, IMAGE, SHA, fixture


APP = Path(__file__).resolve().parents[2] / updater.APP
REQUIRED = "1" * 40
COMPANION = "2" * 40


def run(kind, sha, number, run_id):
    repository = {"full_name": updater.REPO}
    return dict(id=run_id, head_sha=sha, run_number=number, run_attempt=2,
                path=".github/workflows/" + updater.WORKFLOW[kind],
                head_branch="main", event="push", status="completed", conclusion="success",
                repository=repository, head_repository=repository)


class WatchtowerTest(unittest.TestCase):
    def setUp(self):
        self.text = APP.read_text()
        old = updater.read_pins(self.text)
        self.old = old["app_sha"]
        self.app = run("app", SHA, old["app_number"] + 1, 202)
        self.ebay = run("compliance", COMPANION, 40, old["compliance_run"] + 1)
        self.releases = {
            "app": [self.app, dict(self.app, run_number=self.app["run_number"] + 2, conclusion="failure"),
                    dict(self.app, run_number=self.app["run_number"] + 1, conclusion="cancelled")],
            "compliance": [self.ebay],
        }
        self.history = [self.old, COMPANION, REQUIRED, SHA]
        self.files = []
        self.producers = updater.PRODUCERS.copy()
        fake = patch.object(updater, "api", side_effect=self.api)
        self.requests = fake.start()
        self.addCleanup(fake.stop)

    def api(self, path, *, log=False):
        if path == "git/ref/heads/main":
            return {"object": {"sha": self.history[-1]}}
        if path.startswith("compare/"):
            base, head = path.split("/")[1].split("?")[0].split("...")
            ahead = self.history.index(base) < self.history.index(head)
            return dict(status="ahead" if ahead else "behind",
                        merge_base_commit={"sha": base}, files=self.files)
        if path.startswith("contents/"):
            return {"sha": self.producers[path[9:].split("?")[0]]}
        for kind, release in (("app", self.app), ("compliance", self.ebay)):
            if path == f"actions/workflows/{updater.WORKFLOW[kind]}/runs?branch=main&event=push&per_page=100":
                return {"workflow_runs": self.releases[kind]}
            jobs, content = fixture(kind)
            for job in jobs:
                job.update(run_id=release["id"], head_sha=release["head_sha"])
            root = f"actions/runs/{release['id']}"
            if path == root:
                return release
            if path == root + "/attempts/2/jobs?per_page=100":
                return dict(jobs=jobs, total_count=len(jobs))
            if path == f"actions/jobs/{jobs[-1]['id']}/logs" and log:
                return content.replace(SHA, release["head_sha"]).replace("main.75.", f"main.{release['run_number']}.")
        self.fail(f"Unexpected API request {path}")

    def test_gate_off_or_malformed_never_contacts_github(self):
        with patch.dict(os.environ, WATCHTOWER_REQUIRED_COMMIT=""), patch("sys.argv", ["updater", "--write"]):
            updater.main()
        with self.assertRaises(ValueError):
            updater.proposal(self.text, "main")
        self.requests.assert_not_called()

    def test_wait_for_required_commit(self):
        self.history = [self.old, COMPANION, SHA, REQUIRED]
        self.assertEqual(updater.proposal(self.text, REQUIRED), (self.text, {}))

    def test_success_newer_than_pin_with_separate_compliance_build(self):
        self.files = [{"filename": "backend/Watchtower.Scheduler/other.cs"}]
        text, output = updater.proposal(self.text, REQUIRED)
        self.assertEqual(output["commit"], SHA)
        self.assertEqual(output["compliance_commit"], COMPANION)
        self.assertEqual(output["chart"], CHART)
        self.assertEqual(output["image"], IMAGE)
        self.assertEqual(updater.proposal(text, REQUIRED)[0], text)

    def test_reject_untrusted_or_missing_evidence(self):
        for kind in self.releases:
            with self.subTest(kind=kind), patch.dict(self.releases[kind][0], event="pull_request"), self.assertRaises(ValueError):
                updater.proposal(self.text, REQUIRED)
            with self.subTest(kind=kind), patch.dict(self.releases[kind][0], conclusion="failure"), self.assertRaises(ValueError):
                updater.proposal(self.text, REQUIRED)
        self.producers["scripts/package-chart.sh"] = "0" * 40
        with self.assertRaises(ValueError):
            updater.proposal(self.text, REQUIRED)

    def test_reject_stale_compliance_or_truncated_compare(self):
        for self.files in ([dict(filename="global.json")],
                           [dict(filename="new", previous_filename="backend/Watchtower.EbayIdentity/file.cs")],
                           [dict(filename="other")] * 300):
            with self.assertRaises(ValueError):
                updater.proposal(self.text, REQUIRED)

    def test_reject_rollback(self):
        self.history = [COMPANION, REQUIRED, SHA, self.old]
        with self.assertRaises(ValueError):
            updater.proposal(self.text, REQUIRED)

    def test_preview_write_and_noop(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, WATCHTOWER_REQUIRED_COMMIT=REQUIRED):
            manifest = Path(folder) / "app"
            manifest.write_text(self.text)
            output = Path(folder) / "outputs"
            with patch.object(updater, "APP", manifest), contextlib.redirect_stdout(io.StringIO()) as preview:
                with patch("sys.argv", ["updater"]):
                    updater.main()
                self.assertIn(CHART, preview.getvalue())
                self.assertEqual(manifest.read_text(), self.text)
                with patch("sys.argv", ["updater", "--write", "--output", str(output)]):
                    updater.main()
                    self.assertIn(CHART, manifest.read_text())
                    self.assertIn("changed=true", output.read_text())
                    output.write_text("")
                    updater.main()
                    self.assertEqual(output.read_text(), "")


if __name__ == "__main__":
    unittest.main()
