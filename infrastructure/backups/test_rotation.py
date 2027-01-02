"""Local restic end-to-end tests, using disposable files and a simulated pg_dump."""
import json
import os
from pathlib import Path
import shutil
import subprocess as sp
import tempfile
import unittest

CHART = Path(__file__).resolve().parents[1] / "configs" / "nightly-backups"


class Rotation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.env = dict(PATH=str(self.root) + os.pathsep + os.environ["PATH"],
                        HOME=str(self.root), TMPDIR=str(self.root), KEEP_LAST="1",
                        RESTIC_REPOSITORY=str(self.root / "repo"), RESTIC_PASSWORD="test-only",
                        RESTIC_CACHE_DIR=str(self.root / "cache"))
        self.assertTrue(shutil.which("restic"), "Add restic 0.20.0 to PATH for the offline tests")
        self.restic("init", "--repository-version", "2")
        self.env["EXPECTED_REPOSITORY_ID"] = json.loads(self.restic("cat", "config"))["id"]
        self.script = (CHART / "backup.sh").read_text().replace("/proc/self/mountinfo", "./mountinfo")
        self.script = self.script.replace("/source/", str(self.root) + "/source/")

    def restic(self, *args):
        return sp.check_output(["restic", *args], env=self.env, cwd=self.root)

    def simulate(self, name, body):
        prog = self.root / name
        prog.write_text("#!/bin/sh\n" + body + "\n")
        prog.chmod(0o700)

    def backup(self, source, success=True, **extra):
        r = sp.run(["bash", "-c", self.script], cwd=self.root,
                   env={**self.env, "BACKUP_SOURCE": source, **extra}, capture_output=True)
        self.assertEqual(r.returncode == 0, success,
                         (r.stdout, r.stderr, (self.root / "diagnostics").read_text()))

    def verified(self):
        return [s["id"] for s in json.loads(self.restic("snapshots", "--json", "--tag", "verified"))]

    def test_postgres(self):
        app = "watchtower-postgres"
        self.simulate("psql", "echo t")
        self.simulate("pg_dump", 'echo "$PAYLOAD"')
        self.simulate("pg_restore", 'test "$(cat)" = "$PAYLOAD"')
        self.backup(app, PAYLOAD="good")
        old, = self.verified()
        self.simulate("pg_dump", "echo partial; exit 1")
        self.backup(app, False, PAYLOAD="partial")
        self.assertEqual(self.verified(), [old])
        self.simulate("pg_dump", "echo damaged")
        self.backup(app, False, PAYLOAD="expected")
        self.assertEqual(self.verified(), [old])
        self.assertEqual(self.restic("dump", old, "/watchtower.dump"), b"good\n")
        self.simulate("pg_dump", "echo new")
        self.backup(app, PAYLOAD="new")
        latest, = self.verified()
        self.assertNotEqual(old, latest)
        self.assertEqual(len(json.loads(self.restic("snapshots", "--json"))), 1)
        self.assertEqual(self.restic("dump", latest, "/watchtower.dump"), b"new\n")

    def test_shared_postgres(self):
        app = "shared-postgres"
        pg = self.root / "pg"
        pg.mkdir()
        self.script = (CHART / "shared-postgres.sh").read_text().replace("/pg/", str(pg) + "/")
        self.script = self.script.replace("/tools:/usr/lib/postgresql/18/bin:", "")
        self.env.update(PGHOST="aether-postgres-rw.postgresql.svc", PGSSLMODE="verify-full",
                        DBS="authentik aveon")
        self.simulate("psql", """
case "$*" in
  *datistemplate*) for db in $DBS; do echo "$db"; done ;;
  *) test "$PGPASSWORD" = "key-$3" && echo t ;;
esac""")
        self.simulate("pg_dump", """
echo "$PGPASSWORD"
test "$PGPASSWORD" != "$FAIL_DUMP"
""")
        self.simulate("pg_restore", 'test "$(cat)" != "$FAIL_RESTORE"')
        for db in self.env["DBS"].split():
            (pg / db).write_text("key-" + db)
        self.backup(app)
        first = set(self.verified())
        self.assertEqual(len(first), 2)
        self.backup(app, INITIAL_TRIAL="yes")
        self.assertTrue(first < set(self.verified()))
        first = set(self.verified())
        self.env["DBS"] += " bugsink umami"
        self.backup(app, False)  # Database exists but credentials are missing.
        for db in ("bugsink", "umami"):
            (pg / db).write_text("key-" + db)
        self.backup(app, False, FAIL_DUMP="key-aveon")
        self.backup(app, False, FAIL_RESTORE="key-umami")
        self.assertEqual(first, set(self.verified()))
        self.backup(app)
        self.backup(app)
        current = set(self.verified())
        self.assertFalse(first & current)
        self.assertEqual(len(current), 4)
        snaps = json.loads(self.restic("snapshots", "--json"))
        self.assertEqual(len(snaps), 4)
        for db in self.env["DBS"].split():
            path = "/" + db + ".dump"
            snap, = [s for s in snaps if s["paths"] == [path]]
            self.assertEqual(self.restic("dump", snap["id"], path), ("key-" + db + "\n").encode())
        self.backup(app, False, DBS="authentik aveon bugsink")
        self.backup(app, False, DBS="authentik aveon unsupported")
        self.assertEqual(current, set(self.verified()))

    def test_devstation(self):
        app = "agent-devstation"
        home = self.root / "source/home"
        work = self.root / "source/workspaces"
        mounts = self.root / "mountinfo"
        for src in (home, work):
            src.mkdir(parents=True)
            (src / ".demo").write_text(src.name)
        rows = "".join(f"1 0 0:1 / {p} ro,relatime - xfs disk rw\n" for p in (home, work))
        mounts.write_text(rows.replace(" ro,", " rw,"))
        self.backup(app, False)
        mounts.write_text(rows)
        self.backup(app, False, EXPECTED_REPOSITORY_ID="0" * 64)
        self.backup(app)
        first, = self.verified()
        (work / ".demo").unlink()
        self.backup(app, False)
        self.assertEqual(self.verified(), [first])
        (work / ".demo").write_text("new project")
        self.backup(app)
        latest, = self.verified()
        self.assertNotEqual(latest, first)
        target = self.root / "restore"
        self.restic("restore", latest, "--verify", "--target", str(target))
        for src in (home, work):
            self.assertEqual((target / str(src).lstrip("/") / ".demo").read_bytes(),
                             (src / ".demo").read_bytes())


if __name__ == "__main__":
    unittest.main()
