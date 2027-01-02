"""S3 and Kubernetes operations are mocked. No Aether access."""
import base64
import contextlib
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import repositories as r

BUCKET = "aether-agent-devstation"
KEYS = ("demo-access", "demo-secret", "demo-password")


class Repos(unittest.TestCase):
    def setUp(self):
        self.secret = None
        self.empty = True
        self.config = None
        self.writes = []
        self.backups = []
        self.live = True

    def poll(self):
        return None if self.live else 1

    def fake(self, *args, data=None, env=None):
        for key in KEYS:
            self.assertNotIn(key, repr(args))
        if args[0] == "kubectl":
            self.assertEqual(args[1:5], ("--context", "admin@aether", "--namespace", "agent-devstation"))
            if "create" in args:
                self.assertIsNone(self.secret)
                self.assertIn("-", args)
                self.secret = json.loads(data)
                self.writes.append("secret")
            return json.dumps(self.secret) if self.secret else ""
        if args[0] == "aws":
            self.assertNotIn("RESTIC_PASSWORD", env)
            self.assertIn("list-objects-v2", args)
            return json.dumps({"Name": BUCKET, "KeyCount": int(not self.empty), "IsTruncated": False})
        self.assertEqual(args[0], "restic")
        self.assertEqual(env["RESTIC_REPOSITORY"], "s3:http://127.0.0.1:19000/" + BUCKET)
        if "init" in args:
            self.assertTrue(self.empty)
            self.writes.append("init")
            self.empty = False
            self.config = {"version": 2, "id": "e" * 64}
        if "snapshots" in args:
            self.assertIn("verified", args)
            self.assertIn("--no-lock", args)
            return json.dumps(self.backups)
        if self.config is None:
            raise SystemExit("unreadable")
        return json.dumps(self.config)

    def call(self, stage=True):
        with patch.object(r.p, "run", self.fake), contextlib.redirect_stdout(io.StringIO()):
            return r.inspect((19000, self), BUCKET, KEYS, "/test", stage)

    def test_create_once(self):
        self.assertTrue(self.call())
        self.assertTrue(self.call())
        self.assertEqual(self.writes, ["init", "secret"])
        self.assertTrue(self.secret["immutable"])
        self.assertEqual(self.secret["metadata"]["name"], "agent-devstation-backup")
        for field, value in zip(r.CREDENTIALS, KEYS):
            self.assertEqual(base64.b64decode(self.secret["data"][field]).decode(), value)
        self.assertFalse(self.call(False))
        self.backups = [{"time": r.dt.datetime.now(r.dt.timezone.utc).isoformat()}]
        self.assertTrue(self.call(False))
        self.assertEqual(self.writes, ["init", "secret"])

    def test_shared_snapshots_checked_individually(self):
        self.assertEqual(r.NAMESPACES["aether-shared-postgres"], "postgresql")
        now = r.dt.datetime.now(r.dt.timezone.utc)
        snaps = [{"time": now.isoformat(), "paths": [f"/{db}.dump"]} for db in ("authentik", "aveon")]
        db = {"spec": {"cluster": {"name": "aether-postgres"}, "name": "umami"}}
        with patch.object(r.p, "run") as api, contextlib.redirect_stdout(io.StringIO()):
            api.return_value = json.dumps({"items": []})
            self.assertTrue(r.shared_status(snaps))
            api.return_value = json.dumps({"items": [db]})
            self.assertFalse(r.shared_status(snaps))
            snaps.append({"time": (now - r.dt.timedelta(hours=31)).isoformat(), "paths": ["/umami.dump"]})
            self.assertFalse(r.shared_status(snaps))
            snaps.append({"time": now.isoformat(), "paths": ["/umami.dump"]})
            self.assertTrue(r.shared_status(snaps))
            snaps[0]["paths"] = ["/other.dump"]
            with self.assertRaises(SystemExit):
                r.shared_status(snaps)

    def test_nonempty_and_missing_config(self):
        self.empty = False
        with self.assertRaises(SystemExit):
            self.call()
        self.assertFalse(self.writes)

    def test_lost_repository_never_reinitialized(self):
        self.call()
        self.config, self.empty = None, True
        with self.assertRaises(SystemExit):
            self.call()
        self.assertEqual(self.writes, ["init", "secret"])

    def test_identity_change(self):
        self.call()
        self.config["id"] = "a" * 64
        with self.assertRaises(SystemExit):
            self.call()
        self.assertEqual(self.writes, ["init", "secret"])

    def test_unknown_secret(self):
        self.secret = {"metadata": {"name": "agent-devstation-backup"}}
        with self.assertRaises(SystemExit):
            self.call()
        self.assertFalse(self.writes)

    def test_tunnel_must_be_running(self):
        self.live = False
        with self.assertRaises(SystemExit):
            self.call()
        self.assertFalse(self.writes)


if __name__ == "__main__":
    unittest.main()
