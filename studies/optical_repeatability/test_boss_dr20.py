import json
import unittest

import numpy as np

from boss_dr20 import CMF, GRID, HERE, RGB, colour_ratio


class BossColourTests(unittest.TestCase):
    def test_native_pixel_error_matches_finite_differences(self):
        # A sparse spectrum forces many 1 nm samples to share native pixels.
        w = np.array([399., 451., 524., 604., 652., 701.])
        f = np.array([2., 3., 4., 3.5, 2.5, 2.])
        iv = np.arange(1., 7.)
        mask = np.zeros(len(w), int)
        mask[3] = 1
        actual = colour_ratio(w, f, iv, mask)
        def ratio(flux):
            grid_flux = np.interp(GRID, w[mask == 0], flux[mask == 0])
            red, green, _ = RGB @ (CMF.T @ grid_flux)
            return green/red
        grad = np.array([(ratio(f+df)-ratio(f-df))/2e-5 for df in np.eye(len(w))*1e-5])
        sigma = np.sqrt(np.sum(grad**2 / iv))
        np.testing.assert_allclose(actual["ci95_ivar"], ratio(f)+np.array([-1, 1])*1.96*sigma)
        self.assertAlmostEqual(sum(actual["g_minus_r_per_y_by_band"]), actual["g_minus_r_per_y"])
        np.testing.assert_allclose(actual["bracket_ends_nm"], [524., 652.])

    def test_no_extrapolation_after_mask(self):
        wave = np.arange(400., 701.)
        flags = np.zeros(len(wave), int)
        flags[-1] = 1
        with self.assertRaisesRegex(ValueError, "bracket"):
            colour_ratio(wave, np.ones_like(wave), np.ones_like(wave), flags)

    def test_frozen_physical_exposures_and_epoch_reuse(self):
        r = json.loads((HERE/"boss-dr20-result.json").read_text())
        daily = r["daily"]
        self.assertEqual(set(daily), {"60225","60226","60256","60263","60265"})
        self.assertEqual([m for m,n in daily.items() if n["valis_daily_primary"]], ["60263"])
        primary = daily["60263"]["metadata"]
        self.assertEqual(primary["field_quality"], "good")
        self.assertEqual(sorted(s.split("-")[:2] for s in primary["expid_cards"]),
                         [["b1","00361452"], ["r1","00361452"]])
        self.assertEqual(r["excluded_epoch_coadds"]["60263"]["mjd_list"], [60256,60263])
        for m,n in daily.items():
            self.assertEqual(n["full_daily_extension"], f"MJD_EXP_{m}-00")
            self.assertGreater(n["or_mask_diagnostic"]["bracket_ends_nm"][1], 700)
            self.assertAlmostEqual(sum(n["coadd"]["g_minus_r_per_y_by_band"]), n["coadd"]["g_minus_r_per_y"])
        total = daily["60256"]["coadd"]["g_minus_r_per_y"] - daily["60263"]["coadd"]["g_minus_r_per_y"]
        self.assertAlmostEqual(r["contrast_60256_minus_60263"]["sum"], total)
