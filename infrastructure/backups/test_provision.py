"""Offline provisioner tests. No real processes, devices or credentials."""
import contextlib
import io
import json
from pathlib import Path
import runpy
import sys
import types
import unittest
from unittest.mock import patch

P = runpy.run_path(str(Path(__file__).with_name("provision.py")))
NAMES = P["BUCKETS"]


class Provision(unittest.TestCase):
    def setUp(self):
        self.items = {P["ADMIN"]: {"username": "HIDDENadmin", "password": "HIDDENroot"}}
        self.buckets = {"watchtower-media"}
        self.keys = {}
        self.reads = []
        self.ready = True
        self.uid = "hdd-id"
        self.context = "admin@aether"
        self.failure = None
        self.extra = []
        self.policies = {}
        self.notes = {}
        self.preview = []
        self.alias_directory = None

    def fake(self, cmd, **kw):
        prog = cmd[0]
        self.assertNotIn("HIDDEN", repr(cmd))
        self.assertTrue(kw["capture_output"])
        result = types.SimpleNamespace(returncode=0, stdout="", stderr="")
        if prog == "kubectl":
            if "config" in cmd:
                result.stdout = self.context
            elif "pv" in cmd:
                result.stdout = json.dumps({"metadata": {}, "spec": {
                    "claimRef": {"uid": "hdd-id", "namespace": "watchtower", "name": "watchtower-objects"},
                    "local": {"path": "/var/mnt/storage/watchtower-minio"}},
                    "status": {"phase": "Bound"}})
            elif "pvc" in cmd:
                result.stdout = json.dumps({"status": {"phase": "Bound"},
                    "metadata": {"uid": self.uid}, "spec": {"volumeName": "watchtower-objects"}})
            else:
                result.stdout = json.dumps({"items": [{"metadata": {"name": "verified-pod"}, "spec": {
                    "containers": [{"name": "minio", "volumeMounts": [
                        {"name": "data", "mountPath": "/data", "subPath": "data"}]}],
                    "nodeName": "aether-02", "volumes": [{"name": "data", "persistentVolumeClaim": {
                        "claimName": "watchtower-objects"}}]}, "status": {
                    "initContainerStatuses": [{"name": "check-storage", "state": {"terminated": {"exitCode": 0}}}],
                    "containerStatuses": [{"name": "minio", "ready": self.ready}]}}]})
        elif prog == "op":
            if cmd[1] == "read":
                item, key = cmd[-1].split("/")[-2:]
                self.reads.append(item)
                result.stdout = self.items[item][key]
            elif cmd[2] == "list":
                result.stdout = json.dumps([{"title": k, "id": k} for k in self.items] + self.extra)
            elif cmd[2] == "get":
                result.stdout = json.dumps(self.notes[cmd[3]])
            else:
                obj = json.loads(kw["input"])
                n = obj["title"]
                self.assertNotIn(n, self.items)
                self.assertTrue(all(f["type"] == "CONCEALED" for f in obj["fields"]))
                self.assertEqual(obj["category"], "SECURE_NOTE")
                self.assertIn("aether-backups-v1", obj["tags"])
                if "--dry-run" in cmd:
                    self.preview.append(n)
                    if self.failure == "template":
                        obj["category"] = "LOGIN"
                else:
                    self.assertIn(n, self.preview)
                    self.items[n] = {f["label"]: f["value"] for f in obj["fields"]}
                    self.notes[n] = obj
                result.stdout = json.dumps(dict(obj, id=n))
        elif prog == "mc":
            if "--version" in cmd:
                result.stdout = "mc version RELEASE.2025-08-13T08-35-41Z"
                return result
            if "--help" in cmd:
                self.assertNotIn("MC_HOST_store", kw["env"])
                result.stdout = " ".join(f for f in ("--name", "--policy") if f != self.failure)
                return result
            if "import" in cmd:
                self.assertNotIn("MC_HOST_store", kw["env"])
                self.alias_directory = Path(cmd[cmd.index("--config-dir") + 1])
                self.assertEqual(self.alias_directory.stat().st_mode & 0o777, 0o700)
                alias = json.loads(kw["input"])
                self.assertEqual(alias["secretKey"], self.items[P["ADMIN"]]["password"])
                self.assertEqual(alias["url"], "http://127.0.0.1:19000")
                result.stdout = kw["input"]
                if self.failure == "import":
                    result.returncode = 1
                return result
            if self.alias_directory:
                self.assertNotIn("MC_HOST_store", kw["env"])
                self.assertEqual(Path(kw["env"]["HOME"]), self.alias_directory)
            else:
                self.assertEqual(kw["env"]["MC_HOST_store"], "http://HIDDENadmin:HIDDENroot@127.0.0.1:19000")
            if "mb" in cmd:
                n = cmd[-1].split("/")[-1]
                self.assertIn(n, self.preview)
                self.assertNotIn(n, self.buckets)
                if self.failure == n:
                    result.returncode = 1
                    return result
                self.buckets.add(n)
            else:
                n = cmd[cmd.index("--name") + 1]
                self.assertNotIn(n, self.policies)
                self.policies[n] = json.loads(Path(cmd[-1]).read_text())
                self.keys["HIDDEN" + n] = n
                result.stdout = json.dumps({"status": "success", "accessKey": "HIDDEN" + n, "secretKey": "HIDDENs" + n})
        elif prog == "aws":
            who = kw["env"]["AWS_ACCESS_KEY_ID"]
            if "list-buckets" in cmd:
                result.stdout = json.dumps({"Buckets": [{"Name": n} for n in self.buckets]})
            elif "get-bucket-policy" in cmd:
                if who != "HIDDENadmin":
                    if self.failure != "admin":
                        result.returncode, result.stderr = 254, "(AccessDenied)"
                elif self.failure != "public":
                    result.returncode, result.stderr = 254, "(NoSuchBucketPolicy)"
            elif cmd[-1] not in self.buckets:
                result.returncode, result.stderr = 254, "(404)"
            elif cmd[-1] != self.keys[who] and self.failure != "cross":
                result.returncode, result.stderr = 254, "(403)"
        else:
            self.fail("unexpected command")
        if self.failure == prog:
            result.returncode, result.stderr = 1, "HIDDENerror"
        return result

    def execute(self, mode):
        proc = types.SimpleNamespace(poll=lambda: None)
        out = io.StringIO()
        with patch("subprocess.run", side_effect=self.fake), patch("subprocess.Popen", side_effect=AssertionError), \
                patch.dict(P["main"].__globals__, tunnel=lambda pod: contextlib.nullcontext((19000, proc))), \
                patch.object(sys, "argv", ["provision.py", mode]), contextlib.redirect_stdout(out):
            try:
                P["main"]()
            finally:
                self.assertNotIn("HIDDEN", out.getvalue())

    def test_setup_and_private_check(self):
        self.execute("--create")
        for n in NAMES:
            self.assertEqual(set(self.items[n]), {"accessKey", "secretKey", "password"})
            bucket, objects = self.policies[n]["Statement"]
            self.assertEqual(bucket["Resource"], ["arn:aws:s3:::" + n])
            self.assertEqual(objects["Resource"], ["arn:aws:s3:::" + n + "/*"])
            self.assertEqual(set(bucket["Action"]), {"s3:ListBucket", "s3:GetBucketLocation", "s3:ListBucketMultipartUploads"})
            self.assertEqual(set(objects["Action"]), {"s3:GetObject", "s3:PutObject", "s3:DeleteObject",
                                                      "s3:AbortMultipartUpload", "s3:ListMultipartUploadParts"})
        self.reads.clear()
        self.execute("--check")
        self.assertEqual(set(self.reads), set(NAMES))
        self.reads.clear()
        del self.items[P["ADMIN"]]
        self.execute("--create")
        self.assertEqual(set(self.reads), set(NAMES))
        self.assertEqual(self.preview, list(NAMES))

    def test_support_before_mutation(self):
        for failure in ("--name", "--policy", "template"):
            self.failure = failure
            with self.assertRaises(SystemExit):
                self.execute("--create")
            self.assertEqual(self.buckets, {"watchtower-media"})
            self.assertFalse(self.notes)

    def test_private_alias_stdin_and_cleanup(self):
        self.items[P["ADMIN"]]["password"] = "HIDDENroot:/@%&!*"
        self.failure = "import"
        with self.assertRaises(SystemExit):
            self.execute("--create")
        self.assertFalse(self.alias_directory.exists())
        self.assertFalse(self.notes)
        self.failure = None
        self.execute("--create")
        self.assertFalse(self.alias_directory.exists())

    def first_pair_only(self):
        self.failure = NAMES[1]
        with self.assertRaises(SystemExit):
            self.execute("--create")
        self.assertEqual(set(self.notes), {NAMES[0]})
        self.failure = None

    def test_resume_only_missing_pair(self):
        self.first_pair_only()
        original = dict(self.items[NAMES[0]])
        self.preview.clear()
        self.execute("--create")
        self.assertEqual(self.items[NAMES[0]], original)
        self.assertEqual(self.preview, list(NAMES[1:]))

    def test_add_shared_to_installed_pair(self):
        self.assertEqual(NAMES[2], "aether-shared-postgres")
        self.failure = NAMES[2]
        with self.assertRaises(SystemExit):
            self.execute("--create")
        original = {n: dict(self.items[n]) for n in NAMES[:2]}
        self.preview.clear()
        self.failure = None
        self.execute("--create")
        self.assertEqual(self.preview, [NAMES[2]])
        self.assertEqual({n: self.items[n] for n in original}, original)
        self.items[NAMES[2]]["password"] = self.items[NAMES[0]]["password"]
        with self.assertRaises(SystemExit):
            self.execute("--check")

    def test_no_resume_on_scope_or_origin_failure(self):
        self.first_pair_only()
        for failure in ("public", "cross", "admin"):
            self.failure = failure
            with self.assertRaises(SystemExit):
                self.execute("--create")
        self.failure = None
        del self.notes[NAMES[0]]["tags"]
        with self.assertRaises(SystemExit):
            self.execute("--create")
        self.assertNotIn(NAMES[1], self.buckets)

    def test_reject_unmatched_item(self):
        self.first_pair_only()
        self.buckets.remove(NAMES[0])
        with self.assertRaises(SystemExit):
            self.execute("--create")
        self.assertEqual(self.buckets, {"watchtower-media"})

    def test_reject_preexisting_bucket(self):
        self.buckets.add(NAMES[1])
        with self.assertRaises(SystemExit):
            self.execute("--create")
        self.assertNotIn(NAMES[0], self.buckets)

    def test_reject_ambiguous_titles(self):
        for title in [P["ADMIN"], NAMES[0].upper(), NAMES[1] + " "]:
            self.extra = [{"title": title, "id": "extra"}]
            with self.assertRaises(SystemExit):
                self.execute("--create")
        self.assertFalse(self.reads)

    def test_require_context_and_ready_storage(self):
        self.context = "other"
        with self.assertRaises(SystemExit):
            self.execute("--create")
        self.context, self.ready = "admin@aether", False
        with self.assertRaises(SystemExit):
            self.execute("--create")
        self.assertFalse(self.reads)

    def test_mismatched_claim(self):
        self.uid = "other"
        with self.assertRaises(SystemExit):
            self.execute("--create")
        self.assertFalse(self.reads)

    def test_stop_if_policy_present(self):
        self.failure = "public"
        with self.assertRaises(SystemExit):
            self.execute("--create")
        self.assertFalse(self.keys)

    def test_detect_overbroad_key(self):
        self.failure = "cross"
        with self.assertRaises(SystemExit):
            self.execute("--create")

    def test_tool_error_redacted(self):
        self.failure = "aws"
        with self.assertRaises(SystemExit) as exc:
            self.execute("--create")
        self.assertNotIn("HIDDEN", str(exc.exception))


if __name__ == "__main__":
    unittest.main()
