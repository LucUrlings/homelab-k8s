import unittest
from pathlib import Path

from watchtower_pins import read_pins, update_pins


MANIFEST = Path(__file__).resolve().parents[2] / "clusters/aether/watchtower.yaml"


class WatchtowerPinsTest(unittest.TestCase):
    def setUp(self):
        self.text = MANIFEST.read_text()
        self.old = read_pins(self.text)
        self.app = dict(id=105, head_sha=self.old["app_sha"], chart=self.old["chart"],
                        image="sha256:" + "1" * 64, run_number=self.old["app_number"],
                        run_attempt=self.old["app_attempt"])
        self.compliance = dict(id=self.old["compliance_run"] + 1,
                               head_sha="c" * 40, image="sha256:" + "4" * 64)
        self.new = dict(self.app, run_number=self.app["run_number"] + 1,
                        run_attempt=1, head_sha="b" * 40, chart="sha256:" + "2" * 64)

    def test_chart_only_preserves_compliance_origin_and_every_value(self):
        updated = update_pins(self.text, self.new, None)
        pins = read_pins(updated)
        self.assertEqual(pins["app_sha"], self.new["head_sha"])
        self.assertEqual(pins["chart"], self.new["chart"])
        self.assertEqual(pins["compliance"], self.old["compliance"])
        self.assertEqual(pins["compliance_run"], self.old["compliance_run"])
        if "the same commit as the chart" in self.text:
            self.assertIn(f"Sublevate/Watchtower {self.old['app_sha']}, run ", updated)
        changes = [old.strip() for old, new in zip(self.text.splitlines(), updated.splitlines())
                   if old != new]
        self.assertEqual(len(self.text.splitlines()), len(updated.splitlines()))
        self.assertTrue(all(line.startswith(("# 0.0.0-main.", "targetRevision:", "# Promoted"))
                            for line in changes))
        self.assertEqual(update_pins(updated, self.new, None), updated)

    def test_independent_compliance_and_combined_updates(self):
        for app in (self.app, self.new):
            with self.subTest(app=app):
                result = update_pins(self.text, app, self.compliance)
                pins = read_pins(result)
                self.assertEqual(pins["chart"], app["chart"])
                self.assertEqual(pins["compliance"], self.compliance["image"])
                self.assertEqual(pins["compliance_run"], self.compliance["id"])
                self.assertIn(self.compliance["head_sha"] + ", run ", result)
                self.assertEqual(update_pins(result, app, self.compliance), result)

    def test_noop_and_same_commit_rebuild(self):
        text = self.text.replace("\n", "\r\n")
        self.assertEqual(update_pins(text, self.app, None), text)
        rebuilt = dict(self.app, run_attempt=self.app["run_attempt"] + 1, chart=self.new["chart"])
        result = update_pins(text, rebuilt, None)
        self.assertEqual(result.count("\r\n"), text.count("\r\n"))
        self.assertEqual(read_pins(result)["app_attempt"], rebuilt["run_attempt"])
        with self.assertRaises(ValueError):
            update_pins(result, self.app, None)

    def test_ambiguous_or_untrusted_layout(self):
        for old, replacement in (
            ("automated:\n      enabled: false", "automated:\n      enabled: true"),
            ("      helm:", "      helm:\n        parameters: []"),
            ("          images:", "          images:\n            application: {ref: other}"),
            ("          images:", "          images: {}\n          images:"),
            ("      path: .", "      targetRevision: main\n      path: ."),
            ("  syncPolicy:", "  syncPolicy: {}\n  syncPolicy:"),
            ("sublevate/charts/", "other/charts/"),
            (self.old["chart"], self.old["chart"][:-1]),
        ):
            with self.subTest(old=old), self.assertRaises(ValueError):
                update_pins(self.text.replace(old, replacement), self.new, None)

    def test_reject_inconsistent_or_invalid_publications(self):
        for change in (dict(head_sha=self.new["head_sha"]), dict(chart=self.new["chart"]),
                       dict(run_number=self.app["run_number"] - 1), dict(run_attempt=True),
                       dict(run_number=0), dict(image="latest"), dict(head_sha="d" * 39)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                update_pins(self.text, dict(self.app, **change), None)
        for change in (dict(id=self.old["compliance_run"] - 1), dict(id=True),
                       dict(image="sha256:x"), dict(head_sha="d" * 41)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                update_pins(self.text, self.app, dict(self.compliance, **change))


if __name__ == "__main__":
    unittest.main()
