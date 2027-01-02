"""Render the production Helm chart without a cluster. Requires helm and mikefarah/yq."""
import json
import os
from pathlib import Path
import subprocess as sp
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
CHART = ROOT / "infrastructure/configs/nightly-backups"


def render(*cmd):
    raw = sp.check_output(cmd)
    return [json.loads(row) for row in sp.check_output(
        ["yq", "eval", "-o=json", "-I=0", "." , "-"], input=raw).splitlines() if row.strip()]


class Chart(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.resources = render("helm", "template", "nightly-backups", str(CHART))
        cls.jobs = {r["metadata"]["namespace"]: r for r in cls.resources if r["kind"] == "CronJob"}

    def test_isolated_scope(self):
        self.assertCountEqual([r["kind"] for r in self.resources],
                              ["NetworkPolicy"] * 6 + ["CronJob"] * 3 + ["PrometheusRule"])
        self.assertEqual(set(self.jobs), {"watchtower", "agent-devstation", "postgresql"})
        self.assertEqual(len([r for r in self.resources if r["kind"] == "NetworkPolicy"
                              and r["spec"]["policyTypes"] == ["Ingress", "Egress"]]), 3)
        for ns, job in self.jobs.items():
            spec = job["spec"]
            self.assertEqual(spec["schedule"], "0 4 * * *")
            self.assertEqual(spec["timeZone"], "Europe/Amsterdam")
            self.assertEqual(spec["concurrencyPolicy"], "Forbid")
            self.assertEqual(spec["jobTemplate"]["spec"]["backoffLimit"], 1)
            template = spec["jobTemplate"]["spec"]["template"]
            self.assertEqual(template["metadata"]["labels"]["app.kubernetes.io/part-of"], "nightly-backups")
            self.assertEqual(template["metadata"]["labels"]["app.kubernetes.io/name"], job["metadata"]["name"])
            pod = template["spec"]
            self.assertFalse(pod["automountServiceAccountToken"])
            self.assertFalse(any("hostPath" in v for v in pod["volumes"]))
            c, = pod["containers"]
            self.assertEqual(c["envFrom"], [{"secretRef": {"name": job["metadata"]["name"]}}])
            env = {e["name"]: e.get("value") for e in c["env"]}
            self.assertEqual(env["RESTIC_REPOSITORY"],
                             "s3:http://watchtower-minio.watchtower.svc.cluster.local:9000/aether-" + env["BACKUP_SOURCE"])
            self.assertEqual(env["BACKUP_SOURCE"] + "-backup", job["metadata"]["name"])
            self.assertEqual(env["KEEP_LAST"], "1")
            script = "shared-postgres.sh" if ns == "postgresql" else "backup.sh"
            self.assertEqual(c["args"][0].strip(), (CHART / script).read_text().strip())
            for container in pod.get("initContainers", []) + [c]:
                self.assertRegex(container["image"], "@sha256:[a-f0-9]{64}$")
                self.assertFalse(container["securityContext"]["allowPrivilegeEscalation"])
                self.assertTrue(container["securityContext"]["readOnlyRootFilesystem"])

    def test_database(self):
        pod = self.jobs["watchtower"]["spec"]["jobTemplate"]["spec"]["template"]["spec"]
        self.assertTrue(pod["securityContext"]["runAsNonRoot"])
        self.assertEqual(pod["nodeSelector"]["kubernetes.io/hostname"], "aether-02")
        self.assertTrue(all("emptyDir" in v for v in pod["volumes"]))
        c, = pod["containers"]
        pg, = render("cat", str(ROOT / "applications/watchtower/postgres.yaml"))
        self.assertEqual(c["image"], pg["spec"]["imageName"])
        creds = next(e for e in c["env"] if e["name"] == "PGPASSWORD")
        self.assertEqual(creds["valueFrom"]["secretKeyRef"], {"name": "watchtower-postgres", "key": "password"})

    def test_shared_postgres(self):
        job = self.jobs["postgresql"]
        self.assertEqual(job["metadata"]["name"], "shared-postgres-backup")
        pod = job["spec"]["jobTemplate"]["spec"]["template"]["spec"]
        self.assertEqual(pod["nodeSelector"]["kubernetes.io/hostname"], "aether-02")
        self.assertTrue(pod["securityContext"]["runAsNonRoot"])
        c, = pod["containers"]
        env = {e["name"]: e.get("value") for e in c["env"]}
        self.assertEqual(env["PGHOST"], "aether-postgres-rw.postgresql.svc")
        self.assertEqual(env["PGSSLMODE"], "verify-full")
        self.assertEqual(env["PGSSLROOTCERT"], "/pg/ca.crt")
        self.assertIn("default_transaction_read_only=on", env["PGOPTIONS"])
        self.assertNotIn("PGPASSWORD", env)
        self.assertIn({"name": "pg-credentials", "mountPath": "/pg", "readOnly": True}, c["volumeMounts"])
        volume, = [v["projected"] for v in pod["volumes"] if "projected" in v]
        sources = {s["secret"]["name"]: s["secret"] for s in volume["sources"]}
        self.assertEqual(sources.pop("aether-postgres-ca")["items"], [{"key": "ca.crt", "path": "ca.crt"}])
        for db in ("authentik", "aveon", "bugsink", "umami"):
            src = sources.pop(db + "-postgres")
            self.assertEqual(src["items"], [{"key": "password", "path": db}])
            self.assertEqual(src["optional"], db in ("bugsink", "umami"))
        self.assertFalse(sources)

    def test_shared_network_and_alert(self):
        pol = {(r["metadata"]["namespace"], r["metadata"]["name"]): r["spec"]
               for r in self.resources if r["kind"] == "NetworkPolicy"}
        client = pol["postgresql", "nightly-backups-client"]
        self.assertFalse(client["ingress"])
        self.assertCountEqual([p["port"] for rule in client["egress"] for p in rule["ports"]],
                              [53, 53, 9000, 5432])
        self.assertIn({"to": [{"podSelector": {"matchLabels": {"cnpg.io/cluster": "aether-postgres"}}}],
                       "ports": [{"protocol": "TCP", "port": 5432}]}, client["egress"])
        store, = pol["watchtower", "nightly-backups-shared-s3"]["ingress"]
        self.assertIn({"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "postgresql"}},
                       "podSelector": {"matchLabels": {"app.kubernetes.io/name": "shared-postgres-backup"}}},
                      store["from"])
        alert, = [r for r in self.resources if r["kind"] == "PrometheusRule"]
        expr = alert["spec"]["groups"][0]["rules"][0]["expr"]
        self.assertEqual(expr.count("shared-postgres-backup"), 2)
        self.assertEqual(expr.count("postgresql"), 2)

    def test_first_shared_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            cli = directory / "kubectl"
            cli.write_text("""#!/bin/sh
case "$*" in
  *" create --dry-run=none "*) cat >> "$CAPTURE" ;;
  *" create --dry-run=server "*) cat >/dev/null ;;
  *" get "*|*" wait "*|*" logs "*) exit 0 ;;
  *) exit 99 ;;
esac
""")
            cli.chmod(0o700)
            capture = directory / "manifests"
            env = dict(os.environ, PATH=tmp + os.pathsep + os.environ["PATH"], CAPTURE=str(capture))
            sp.run(["bash", str(Path(__file__).with_name("shared_trial.sh")), "--start"],
                   env=env, check=True)
            data = [json.loads(row) for row in capture.read_text().splitlines()]
        self.assertCountEqual([(o["kind"], o["metadata"]["namespace"], o["metadata"]["name"]) for o in data],
                              [("NetworkPolicy", "postgresql", "nightly-backups-client"),
                               ("NetworkPolicy", "watchtower", "nightly-backups-shared-s3"),
                               ("Job", "postgresql", "shared-postgres-backup-trial")])
        job, = [o for o in data if o["kind"] == "Job"]
        self.assertEqual(job["spec"]["backoffLimit"], 0)
        client, = job["spec"]["template"]["spec"]["containers"]
        self.assertIn({"name": "INITIAL_TRIAL", "value": "yes"}, client["env"])

    def test_files(self):
        pod = self.jobs["agent-devstation"]["spec"]["jobTemplate"]["spec"]["template"]["spec"]
        self.assertEqual(pod["nodeSelector"]["kubernetes.io/hostname"], "aether-01")
        claims = {v["name"]: v["persistentVolumeClaim"] for v in pod["volumes"] if "persistentVolumeClaim" in v}
        c, = pod["containers"]
        self.assertEqual(set(claims), {"home", "workspaces"})
        for name, claim in claims.items():
            self.assertEqual(claim, {"claimName": "agent-devstation-" + name + "-native", "readOnly": True})
            self.assertIn({"name": name, "mountPath": "/source/" + name, "readOnly": True}, c["volumeMounts"])


if __name__ == "__main__":
    unittest.main()
