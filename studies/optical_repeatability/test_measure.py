"""Offline regression tests for target identity, spectral gaps and colour sign."""
import json
import unittest

import numpy as np

from measure import HERE, W, bins, line_window, offset_arcsec, quantities


class RepeatabilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.output = json.loads((HERE / "result.json").read_text())
        cls.targets = json.loads((HERE / "astrometry.json").read_text())["targets"]

    def test_telescope_command_and_pointing_in_original_exposures(self):
        name = "WDJ034301.05-011401.58"
        other = "WDJ015007.75-054141.55"
        rows = json.loads((HERE / "raw-targets.json").read_text())
        epochs = self.output["pairs"][name]["epoch_series"]["xshooter"]
        parents = [raw for epoch in epochs for hdr in epoch["products"].values() for raw in hdr["raw"]]
        self.assertCountEqual(parents, rows.keys())
        for raw in parents:
            h = rows[raw]["fields"]
            self.assertEqual(h["OBJECT"], name)
            self.assertEqual(h["ESO OBS ID"], 4565779)
            early = raw in parents[:4]
            command = (15007.75, -54141.55) if early else (34301.05, -11401.58)
            self.assertEqual((h["ESO TEL TARG ALPHA"], h["ESO TEL TARG DELTA"]), command)
            offsets = [offset_arcsec(h["RA"], h["DEC"], h["MJD-OBS"], self.targets[n])
                       for n in (name, other)]
            self.assertLess(offsets[int(early)], 4)
            self.assertGreater(offsets[int(not early)], 28 * 3600)
        self.assertIn("excluded", epochs[0])
        self.assertNotIn("q", epochs[0])
        self.assertAlmostEqual(epochs[1]["q"], self.output["pairs"][name]["as_delivered"]["q"])

    def test_selection_includes_all_fixed_targets_and_visits(self):
        pairs = self.output["pairs"]
        self.assertEqual(len(pairs), 9)
        eso = [e for p in pairs.values() for e in p["epoch_series"]["xshooter"]]
        desi = [e for p in pairs.values() for e in p["epoch_series"]["desi"]]
        self.assertEqual((len(eso), len(desi)), (18, 29))
        self.assertEqual(sum("q" in e for e in eso), 17)
        self.assertEqual(sum("q" in e for e in desi), 29)
        for e in eso:
            self.assertEqual("q" in e, max(h["offset_arcsec"] for h in e["products"].values()) <= 10)

    def test_negative_bins_and_missing_support(self):
        wave = np.arange(360.025, 830., .05)
        good = np.ones(wave.size, bool)
        good[(wave > 512) & (wave < 514)] = False
        out = bins(wave, -np.ones_like(wave), np.ones_like(wave), good)
        self.assertEqual(out[0, 0], -1)
        self.assertTrue(np.isnan(out[0, W == 512.5]).all())
        out[:, (W >= 500) & (W < 530)] = np.nan
        with self.assertRaisesRegex(ValueError, "gap"):
            quantities(out)

    def test_window_flat_spectrum_and_scale(self):
        flat = np.array([np.ones(len(W)), np.full(len(W), .01)])
        intervention = line_window(flat)
        self.assertAlmostEqual(intervention["fractional_deficit"], 0)
        self.assertAlmostEqual(intervention["q_with_window_replaced"], quantities(7 * flat)["q"])

    def test_green_red_sign_alone_does_not_classify_colour(self):
        normal = self.output["controls"]["spec-5788-56255-0151.fits"]
        self.assertGreater(normal["q"], 0)
        self.assertFalse(normal["green_largest"])
        self.assertGreater(self.output["J1330_published_xy_q"], 0)
