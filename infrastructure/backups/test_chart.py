"""Render the production Helm chart without a cluster. Requires helm and mikefarah/yq."""
import json
from pathlib import Path
import subprocess as sp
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
                              ["NetworkPolicy"] * 4 + ["CronJob"] * 2 + ["PrometheusRule"])
        self.assertEqual(set(self.jobs), {"watchtower", "agent-devstation"})
        self.assertEqual(len([r for r in self.resources if r["kind"] == "NetworkPolicy"
                              and r["spec"]["policyTypes"] == ["Ingress", "Egress"]]), 2)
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
            self.assertEqual(c["args"][0].strip(), (CHART / "backup.sh").read_text().strip())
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
