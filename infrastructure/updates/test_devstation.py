"""Exercise the actual Application and the write path with offline publication fixtures."""

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import devstation as d


class PublicationTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.app = Path(directory.name) / "app.yaml"
        self.output = self.app.with_suffix(".out")
        self.raw = d.APP.read_text()
        source = d.parse(self.raw)["spec"]["sources"][0]
        self.old = source["targetRevision"]
        self.old_digest = source["helm"]["valuesObject"]["image"]["digest"]
        self.rev = "a" * 40 if self.old != "a" * 40 else "b" * 40
        self.run = dict(id=102, run_number=12, run_attempt=1, head_branch="main",
                        head_repository={"full_name": d.REPO}, path=d.WORKFLOW,
                        status="completed", event="push", conclusion="success", head_sha=self.rev)
        self.jobs = [dict(name=name, conclusion="success", head_sha=self.rev, run_id=102)
                     for name in ("manifest", "sign")]
        self.data = {}
        self.previous = self.put({"annotations": {d.RUN_KEY: "11"}})
        self.original = self.raw.replace(self.old_digest, self.previous)
        self.app.write_text(self.original)
        self.index = {"mediaType": d.INDEX, "annotations": {d.RUN_KEY: "12"}, "manifests": []}
        for arch in ("amd64", "arm64"):
            platform = dict(os="linux", architecture=arch)
            config = self.put(dict(**platform, config={"Env": ["DEVSTATION_REVISION=" + self.rev]}))
            manifest = self.put({"config": {"digest": config}})
            self.index["manifests"].append(dict(platform=platform, digest=manifest))
        self.tag = "nightly-" + self.rev
        self.digest = self.put(self.index)
        self.data[self.tag] = self.data[self.digest]
        mocks = contextlib.ExitStack()
        self.addCleanup(mocks.close)
        mocks.enter_context(patch.object(d, "APP", self.app))
        mocks.enter_context(patch.object(d, "fetch", self.fetch))
        self.sign = mocks.enter_context(patch.object(d, "verify_signature"))

    def put(self, obj):
        raw = json.dumps(obj).encode()
        self.data[d.sha(raw)] = raw
        return d.sha(raw)

    def fetch(self, url, headers=""):
        if "/workflows/publish-nightly.yml/runs?" in url:
            return json.dumps({"workflow_runs": [self.run]})
        if "/actions/runs/102/jobs?" in url:
            return json.dumps({"jobs": self.jobs})
        if url.endswith("/actions/runs/102"):
            return json.dumps(self.run)
        if url.startswith("https://ghcr.io/token?"):
            return '{"token":"fixture"}'
        return self.data[url.rsplit("/", 1)[1]]

    def invoke(self, write=True):
        args = ["devstation.py"] + (["--write", "--output", str(self.output)] if write else [])
        with patch.object(sys, "argv", args), contextlib.redirect_stdout(io.StringIO()) as log:
            d.main()
        return log.getvalue()

    def blocked(self, error, message):
        with self.assertRaisesRegex(error, message):
            self.invoke()
        self.assertEqual(self.app.read_text(), self.original)
        self.assertFalse(self.output.exists())

    def test_exact_paired_diff_and_dry_run(self):
        self.assertIn("Dry run", self.invoke(write=False))
        self.assertEqual(self.app.read_text(), self.original)
        self.invoke()
        self.sign.assert_called_with(self.rev, self.digest)
        self.assertEqual(self.app.read_text(), self.raw.replace(self.old, self.rev, 1)
                         .replace(self.old_digest, self.digest, 1))
        self.assertIn("changed=true", self.output.read_text())

    def test_rebuild_of_same_commit_changes_only_digest(self):
        self.app.write_text(self.original.replace(self.old, self.rev))
        before = self.app.read_text()
        self.invoke()
        self.assertEqual(self.app.read_text(), before.replace(self.previous, self.digest))

    def test_already_current(self):
        self.app.write_text(self.original.replace(self.old, self.rev).replace(self.previous, self.digest))
        self.assertIn("Already current", self.invoke())
        self.assertFalse(self.output.exists())

    def test_failed_build(self):
        self.run["conclusion"] = "failure"
        self.blocked(ValueError, "No successful main publication")

    def test_newer_failed_run_is_ignored(self):
        failed = dict(self.run, id=103, run_number=13, conclusion="failure")
        with patch.object(d, "fetch", return_value=json.dumps({"workflow_runs": [failed, self.run]})):
            self.assertEqual(d.latest(), self.run)

    def test_only_main_nightlies_are_eligible(self):
        release = dict(self.run, id=103, run_number=13, event="release",
                       path=".github/workflows/publish-release.yml", head_branch="v1.0.0")
        manual_release = dict(release, id=104, run_number=14, event="workflow_dispatch", head_branch="main")
        tag_push = dict(self.run, id=105, run_number=15, head_branch="v1.0.0")
        runs = [tag_push, manual_release, release]
        with patch.object(d, "fetch", return_value=json.dumps({"workflow_runs": runs + [self.run]})):
            self.assertEqual(d.latest(), self.run)
        with patch.object(d, "fetch", return_value=json.dumps({"workflow_runs": runs})):
            self.blocked(ValueError, "No successful main publication")

    def test_no_rollback(self):
        previous = self.put({"annotations": {d.RUN_KEY: "13"}})
        self.original = self.original.replace(self.previous, previous)
        self.app.write_text(self.original)
        self.blocked(ValueError, "roll back")

    def test_skipped_sign_job(self):
        self.jobs[-1]["conclusion"] = "skipped"
        self.blocked(ValueError, "unsuccessful sign job")

    def test_unsigned_image(self):
        self.sign.side_effect = subprocess.CalledProcessError(1, ["cosign", "verify"])
        self.blocked(subprocess.CalledProcessError, "cosign")

    def test_failed_rebuild_overwrote_tag(self):
        self.index["annotations"][d.RUN_KEY] = "13"
        self.data[self.tag] = json.dumps(self.index).encode()
        self.blocked(ValueError, "publication number")

    def test_missing_arm64(self):
        self.index["manifests"].pop()
        self.data[self.tag] = json.dumps(self.index).encode()
        self.blocked(ValueError, "linux/arm64")

    def test_mismatched_arm_revision(self):
        config = self.put(dict(os="linux", architecture="arm64",
                               config={"Env": ["DEVSTATION_REVISION=" + self.old]}))
        self.index["manifests"][1]["digest"] = self.put({"config": {"digest": config}})
        self.data[self.tag] = json.dumps(self.index).encode()
        self.blocked(ValueError, "Wrong arm64 revision")

    def test_tampered_manifest(self):
        self.data[self.index["manifests"][0]["digest"]] = b"{}"
        self.blocked(ValueError, "Registry bytes differ")

    def test_tag_changes_mid_check(self):
        self.sign.side_effect = lambda *_: self.data.update({self.tag: b"{}"})
        self.blocked(ValueError, "Tag changed")


class SignatureTest(unittest.TestCase):
    def test_cosign_bound_to_main_workflow_revision_and_digest(self):
        with patch("subprocess.run") as verify:
            d.verify_signature("a" * 40, "sha256:" + "1" * 64)
        cmd = verify.call_args.args[0]
        self.assertTrue(verify.call_args.kwargs["check"])
        self.assertEqual(cmd[-1], d.IMAGE + "@sha256:" + "1" * 64)
        self.assertEqual(cmd[cmd.index("--certificate-identity") + 1],
                         "https://github.com/Sublevate/agent-devstation/.github/workflows/"
                         "publish-nightly.yml@refs/heads/main")
        self.assertEqual(cmd[cmd.index("--certificate-github-workflow-sha") + 1], "a" * 40)
        self.assertEqual(cmd[cmd.index("--certificate-oidc-issuer") + 1],
                         "https://token.actions.githubusercontent.com")
