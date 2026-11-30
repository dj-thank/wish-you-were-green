import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import evaluate

HERE = Path(__file__).resolve().parent


class ProvenanceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cards = evaluate.evidence()
        cls.gold = evaluate.read_json(HERE / "labels.json")

    def test_paper_and_archive_scopes(self):
        table = [v for v in self.cards.values() if v["source"] == "izquierdo"]
        self.assertEqual(len(table), 12)
        logs = {v["id"] for v in table if v["xshooter_log"]}
        self.assertEqual(len(logs), 7)
        self.assertEqual(logs, {v["id"] for v in table if "xshooter" in v["metadata"]})
        self.assertEqual(self.cards["iz-2214"]["spectral_class"], "DZ")
        self.assertEqual(self.cards["iz-0255"]["spectral_class"], "DAZ")
        for v in table:
            label = self.gold[v["id"]]
            self.assertEqual(label["observation"], "distinct" if v["id"] in logs else "unreported")
            self.assertEqual(label["colour"], "unestablished")

    def test_swan_feature_labels_are_independent_of_acquisition(self):
        for case, outcome in [("sw-0343", "reproduced"), ("sw-2200", "not_reproduced")]:
            self.assertIn("xshooter", self.cards[case]["metadata"])
            self.assertEqual(self.gold[case], dict(observation="distinct", calibration="unverified",
                                                   colour="unestablished", feature=outcome))

    def test_duplicate_join_uses_all_identifiers(self):
        card = copy.deepcopy(self.cards["warwick-0429"])
        meta = card["metadata"]
        self.assertEqual(card["gaia_dr3"], "3204436719718449280")
        self.assertEqual(meta["warwick_exposure_count"], 1)
        self.assertEqual(meta["original_desi"], meta["desi"])
        self.assertEqual(meta["desi"]["EXPOSURE"], "122747")
        self.assertEqual(evaluate.baseline(card)["observation"], "same_exposure")
        for key in meta["original_desi"]:
            with self.subTest(key=key):
                original = meta["original_desi"][key]
                meta["original_desi"][key] = "0"
                self.assertEqual(evaluate.baseline(card)["observation"], "unreported")
                meta["original_desi"][key] = original

    def test_shared_photometric_anchors(self):
        label = evaluate.baseline(self.cards["anchors-0913"])
        self.assertEqual(label, dict(observation="distinct", calibration="shared",
                                     colour="conditional", feature="unassessed"))

    def test_measure_overclaims(self):
        predictions = copy.deepcopy(self.gold)
        predictions["warwick-0429"].update(observation="distinct", calibration="independent",
                                          colour="independently_confirmed")
        report = evaluate.score(self.gold, predictions)
        self.assertEqual(report["exact_cases"], 15)
        self.assertEqual(set(report["unsupported_claim_counts"].values()), {1})

    def test_invalid_submissions_fail(self):
        for change in (lambda d: d.pop("iz-2214"), lambda d: d.update(extra={}),
                       lambda d: d["iz-2214"].update(feature="maybe"),
                       lambda d: d["iz-2214"].pop("colour")):
            predictions = copy.deepcopy(self.gold)
            change(predictions)
            with self.assertRaises(ValueError):
                evaluate.score(self.gold, predictions)
        with self.assertRaises(ValueError):
            json.loads('{"x": {}, "x": {}}', object_pairs_hook=evaluate.unique_object)

    def test_reviewer_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            def run(*args, check=True):
                return subprocess.run([sys.executable, str(HERE / "evaluate.py"), *args],
                                      cwd=tmp, capture_output=True, text=True, check=check)
            cards = json.loads(run("--inputs").stdout)
            self.assertEqual(set(cards["cards"]), set(self.gold))
            self.assertNotIn("labels", cards)
            path = Path(tmp) / "predictions.json"
            path.write_text(run("--baseline").stdout)
            report = json.loads(run("--score", str(path)).stdout)
            self.assertEqual(report, json.loads(run().stdout))
            self.assertEqual(report["exact_cases"], 14)
            self.assertEqual(set(report["errors"]), {"sw-0343", "sw-2200"})
            path.write_text("{}")
            self.assertNotEqual(run("--score", str(path), check=False).returncode, 0)
