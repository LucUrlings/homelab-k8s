import unittest
from pathlib import Path

from watchtower_pins import read_pins, update_pins


MANIFEST = Path(__file__).resolve().parents[2] / "clusters/aether/watchtower.yaml"


class WatchtowerPinsTest(unittest.TestCase):
    def setUp(self):
        self.text = MANIFEST.read_text()
        self.old = read_pins(self.text)
        self.app = dict(id=105, head_sha=self.old["app_sha"], chart=self.old["chart"],
                        image="sha256:" + "1" * 64, compliance="sha256:" + "4" * 64,
                        run_number=self.old["app_number"],
                        run_attempt=self.old["app_attempt"])
        self.new = dict(self.app, run_number=self.app["run_number"] + 1,
                        run_attempt=1, head_sha="b" * 40, chart="sha256:" + "2" * 64)

    def test_just_chart_and_version_change(self):
        updated = update_pins(self.text, self.new)
        pins = read_pins(updated)
        self.assertEqual(pins["app_sha"], self.new["head_sha"])
        self.assertEqual(pins["chart"], self.new["chart"])
        changes = [old.strip() for old, new in zip(self.text.splitlines(), updated.splitlines())
                   if old != new]
        self.assertEqual(len(self.text.splitlines()), len(updated.splitlines()))
        self.assertEqual(len(changes), 2)
        self.assertTrue(all(line.startswith(("# 0.0.0-main.", "targetRevision:")) for line in changes))
        self.assertNotIn("          images:", updated)
        self.assertEqual(update_pins(updated, self.new), updated)

    def test_noop_and_same_commit_rebuild(self):
        text = self.text.replace("\n", "\r\n")
        self.assertEqual(update_pins(text, self.app), text)
        rebuilt = dict(self.app, run_attempt=self.app["run_attempt"] + 1, chart=self.new["chart"])
        result = update_pins(text, rebuilt)
        self.assertEqual(result.count("\r\n"), text.count("\r\n"))
        self.assertEqual(read_pins(result)["app_attempt"], rebuilt["run_attempt"])
        with self.assertRaises(ValueError):
            update_pins(result, self.app)

    def test_ambiguous_or_untrusted_layout(self):
        for old, replacement in (
            ("automated:\n      enabled: false", "automated:\n      enabled: true"),
            ("      helm:", "      helm:\n        parameters: []"),
            ("          ebay:", "          images:\n            application: {ref: other}\n          ebay:"),
            ("          ebay:", "          images:\n            compliance: {ref: other}\n          ebay:"),
            ("      path: .", "      targetRevision: main\n      path: ."),
            ("  syncPolicy:", "  syncPolicy: {}\n  syncPolicy:"),
            ("sublevate/charts/", "other/charts/"),
            (self.old["chart"], self.old["chart"][:-1]),
        ):
            with self.subTest(old=old), self.assertRaises(ValueError):
                update_pins(self.text.replace(old, replacement), self.new)

    def test_reject_inconsistent_or_invalid_publications(self):
        for change in (dict(head_sha=self.new["head_sha"]), dict(chart=self.new["chart"]),
                       dict(run_number=self.app["run_number"] - 1), dict(run_attempt=True),
                       dict(run_number=0), dict(image="latest"), dict(compliance="missing"),
                       dict(run_attempt=self.app["run_attempt"] + 1, head_sha="d" * 40, chart=self.new["chart"]),
                       dict(head_sha="d" * 39), dict(id=True)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                update_pins(self.text, dict(self.app, **change))


if __name__ == "__main__":
    unittest.main()
