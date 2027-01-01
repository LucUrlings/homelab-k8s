"""Offline release selection, gating and CLI tests. No private repository data."""

import contextlib
import copy
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import watchtower as updater
from test_watchtower_receipts import CHART, COMPLIANCE, IMAGE, SHA, fixture


APP = Path(__file__).resolve().parents[2] / updater.APP
REQUIRED = "1" * 40


def run(sha, number, run_id):
    repository = {"full_name": updater.REPO}
    return dict(id=run_id, head_sha=sha, run_number=number, run_attempt=2,
                path=".github/workflows/" + updater.WORKFLOW,
                head_branch="main", event="push", status="completed", conclusion="success",
                repository=repository, head_repository=repository)


class WatchtowerTest(unittest.TestCase):
    def setUp(self):
        self.text = APP.read_text()
        old = updater.read_pins(self.text)
        self.old = old["app_sha"]
        self.app = run(SHA, old["app_number"] + 1, 202)
        self.releases = [self.app, dict(self.app, run_number=self.app["run_number"] + 2, conclusion="failure"),
                         dict(self.app, run_number=self.app["run_number"] + 1, status="in_progress", conclusion=None)]
        self.history = [self.old, REQUIRED, SHA]
        self.jobs, logs = fixture(self.app)
        self.logs = {f"actions/jobs/{i}/logs": logs[k] for k, i in
                     updater.receipt_jobs(self.app, self.jobs).items()}
        self.current = self.app.copy()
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
                        merge_base_commit={"sha": base}, files=[])
        if path.startswith("contents/"):
            return {"sha": self.producers[path[9:].split("?")[0]]}
        if path == f"actions/workflows/{updater.WORKFLOW}/runs?branch=main&event=push&per_page=100":
            return {"workflow_runs": copy.deepcopy(self.releases)}
        root = f"actions/runs/{self.app['id']}"
        if path == root:
            return self.current
        if path == root + "/attempts/2/jobs?per_page=100":
            return dict(jobs=self.jobs, total_count=len(self.jobs))
        if log and path in self.logs:
            return self.logs[path]
        self.fail(f"Unexpected API request {path}")

    def test_gate_off_or_malformed_never_contacts_github(self):
        with patch.dict(os.environ, WATCHTOWER_REQUIRED_COMMIT=""), patch("sys.argv", ["updater", "--write"]):
            updater.main()
        with self.assertRaises(ValueError):
            updater.proposal(self.text, "main")
        self.requests.assert_not_called()

    def test_wait_for_required_commit(self):
        self.history = [self.old, SHA, REQUIRED]
        self.assertEqual(updater.proposal(self.text, REQUIRED), (self.text, {}))

    def test_single_successful_push_and_attempt(self):
        text, output = updater.proposal(self.text, REQUIRED)
        self.assertEqual(output["commit"], SHA)
        self.assertEqual(output["run"], "202")
        self.assertEqual(output["chart"], CHART)
        self.assertEqual(output["image"], IMAGE)
        self.assertEqual(output["compliance"], COMPLIANCE)
        self.assertEqual({call.args[0] for call in self.requests.call_args_list if call.kwargs.get("log")},
                         set(self.logs))
        for path in self.producers:
            self.requests.assert_any_call(f"contents/{path}?ref={SHA}")
        self.assertEqual(updater.proposal(text, REQUIRED)[0], text)

    def test_reject_untrusted_or_missing_evidence(self):
        for change in (dict(event="pull_request"), dict(head_branch="dev"), dict(conclusion="failure"),
                       dict(path=".github/workflows/publish-ebay-compliance.yml"),
                       dict(head_repository={"full_name": "example/fork"})):
            with self.subTest(change=change), patch.dict(self.app, change), self.assertRaises(ValueError):
                updater.proposal(self.text, REQUIRED)
        for path in self.producers.copy():
            with patch.dict(self.producers, {path: "0" * 40}), self.assertRaises(ValueError):
                updater.proposal(self.text, REQUIRED)
        self.assertFalse(any(c.kwargs.get("log") for c in self.requests.call_args_list))

    def test_incomplete_or_retried_publication(self):
        with patch.dict(self.current, run_attempt=3), self.assertRaises(ValueError):
            updater.proposal(self.text, REQUIRED)
        self.jobs.pop()
        with self.assertRaises(ValueError):
            updater.proposal(self.text, REQUIRED)

    def test_reject_rollback(self):
        self.history = [REQUIRED, SHA, self.old]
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
