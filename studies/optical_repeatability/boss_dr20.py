"""Replay J0429's SDSS DR20 daily optical colours and verify exposure overlap."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

from astropy.io import fits
import numpy as np

from dr19 import TARGETS
from measure import HERE, ROOT, checked_file, compare, offset_arcsec

SDSS_ID = 75756484
CATALOG_ID = 63050395125672911
GAIA_ID = 3204436719718449280
# Fixed rounded D65 XYZ-to-linear-sRGB convention for this replay.
RGB = np.array([[3.2406, -1.5372, -.4986], [-.9689, 1.8758, .0415],
                [.0557, -.2040, 1.0570]])
GRID = np.arange(400, 701)
TABLE = np.loadtxt(ROOT / "reference/CIE_xyz_1931_2deg.csv", delimiter=",")
CMF = TABLE[np.searchsorted(TABLE[:, 0], GRID), 1:].copy()
CMF[[0, -1]] *= .5  # 1 nm trapezoidal integration.


def colour_ratio(wave, flux, ivar, mask):
    good = (mask == 0) & (ivar > 0) & np.isfinite(ivar) & np.isfinite(wave) & np.isfinite(flux)
    w, f, inv = wave[good], flux[good], ivar[good]
    if len(w) < 2 or w[0] > GRID[0] or w[-1] < GRID[-1] or np.any(np.diff(w) <= 0):
        raise ValueError("usable native wavelengths must bracket the grid in increasing order")
    right = np.clip(np.searchsorted(w, GRID), 1, len(w)-1)
    left = right - 1
    gap = w[right] - w[left]
    t = (GRID-w[left])/gap
    sampled = (1-t)*f[left] + t*f[right]
    channels = RGB @ CMF.T
    red, green, blue = channels @ sampled
    # Push the interpolation coefficients back to each independent native pixel
    # before squaring. Several grid nodes can use the same masked-gap endpoints.
    grad_grid = (channels[1] - (green/red)*channels[0]) / red
    grad = np.bincount(left, (1-t)*grad_grid, minlength=len(w))
    grad += np.bincount(right, t*grad_grid, minlength=len(w))
    sigma = np.sqrt(np.sum(grad**2 / inv))
    widest = np.argmax(gap)
    y = sampled @ CMF[:, 1]
    contributions = (channels[1] - channels[0])*sampled/y
    bins = np.minimum((GRID - 400)//50, 5)  # Last bin includes the 700 nm endpoint.
    return {"g_over_r": green/red, "ci95_ivar": [green/red-1.96*sigma, green/red+1.96*sigma],
            "g_over_b": green/blue, "max_bracket_nm": gap[widest],
            "bracket_ends_nm": [w[left[widest]], w[right[widest]]],
            "g_minus_r_per_y": float((green-red)/y),
            "g_minus_r_per_y_by_band": np.bincount(bins, contributions, minlength=6).tolist()}


def integrate(table, mask):
    w = 10.0**table["LOGLAM"].astype(float)/10
    return colour_ratio(w, table["FLUX"].astype(float), table["IVAR"].astype(float), table[mask])


def identity(hdus, source):
    hdr, row = hdus[0].header, hdus["SPALL"].data[0]
    if (int(row["SDSS_ID"]), int(row["CATALOGID"]), int(row["GAIA_ID"])) != (SDSS_ID, CATALOG_ID, GAIA_ID):
        raise ValueError("FITS target identity mismatch")
    if (int(hdr["FIELDID"]), hdr["MJD"], hdr["RUN2D"], hdr["OBSERVAT"], hdr["VACUUM"]) != (
            source["field"], source["mjd"], "v6_2_1", "APO", True):
        raise ValueError("unexpected observing metadata")
    frames = [hdr[key] for key in hdr if key.startswith("EXPID")]
    _, ra, dec, pmra, pmdec = TARGETS["J0429"]
    separation = offset_arcsec(row["FIBER_RA"], row["FIBER_DEC"], hdr["MJD"],
                               dict(ra=ra, dec=dec, pmra=pmra, pmdec=pmdec))
    return {"field": source["field"], "field_quality": row["FIELDQUALITY"],
            "fits_specprimary": int(row["SPECPRIMARY"]), "zwarning": int(row["ZWARNING"]),
            "fiber_offset_arcsec": separation, "sn_median_all": float(row["SN_MEDIAN_ALL"]),
            "optical_prov": row["OPTICAL_PROV"], "exptime_s": hdr["EXPTIME"],
            "nexp_b1": hdr["NEXP_B1"], "nexp_r1": hdr["NEXP_R1"], "expid_cards": frames,
            "mjd_list": [int(m) for m in row["MJD_LIST"].split()]}


def replay(cache, fetch):
    manifest = json.loads((HERE / "boss-dr20-sources.json").read_text())
    if fetch:
        cache.mkdir(exist_ok=True, parents=True)
    entries = [manifest["valis"], *manifest["products"]]
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(lambda src: checked_file(cache, src, fetch), entries))
    valis = json.loads((cache / manifest["valis"]["file"]).read_bytes())
    target = valis["astra"]["source"]
    if (target["sdss_id"], target["catalogid"], target["gaia_dr3_source_id"]) != (SDSS_ID, CATALOG_ID, GAIA_ID):
        raise ValueError("Valis target identity mismatch")
    registry = {(r["product"], r["field"], r["mjd"]): r for r in valis["boss"]}
    published = {(s["product"], s["field"], s["mjd"]) for s in manifest["products"] if s["product"] != "specFull"}
    if published != set(registry):
        raise ValueError("Valis and pinned list of daily/epoch products disagree")
    nights, epochs = {}, {}
    for src in manifest["products"]:
        kind, field, mjd = src["product"], src["field"], src["mjd"]
        with fits.open(cache / src["file"]) as hdus:
            meta = identity(hdus, src)
            if kind == "specLite_epoch":
                epochs[str(mjd)] = meta
                continue
            if meta["mjd_list"] != [mjd]:
                raise ValueError("overlapping dates in a daily product")
            night = nights.setdefault(str(mjd), {})
            if kind == "specLite":
                row = registry[kind, field, mjd]
                night.update(metadata=meta, valis_daily_primary=row["specprimary"],
                             valis_product_id=row["id"], coadd=integrate(hdus["COADD"].data, "AND_MASK"),
                             or_mask_diagnostic=integrate(hdus["COADD"].data, "OR_MASK"))
            else:
                extensions = [h for h in hdus if h.name.startswith("MJD_EXP_")]
                if [h.name for h in extensions] != [f"MJD_EXP_{mjd}-00"]:
                    raise ValueError("unexpected specFull extension inventory")
                night["full_metadata"] = meta
                night["full_daily_extension"] = extensions[0].name
                night["full_daily"] = integrate(extensions[0].data, "AND_MASK")
    for night in nights.values():
        if night.pop("full_metadata") != night["metadata"]:
            raise ValueError("specLite and specFull metadata differ")
    for epoch in epochs.values():
        daily_frames = {frame for m in epoch["mjd_list"] for frame in nights[str(m)]["metadata"]["expid_cards"]}
        if set(epoch["expid_cards"]) != daily_frames:
            raise ValueError("epoch camera exposures disagree with contributing daily products")
    contrast = (np.array(nights["60256"]["coadd"]["g_minus_r_per_y_by_band"])
                - nights["60263"]["coadd"]["g_minus_r_per_y_by_band"])
    return {"sdss_id": SDSS_ID, "gaia_dr3": str(GAIA_ID), "catalogid": str(CATALOG_ID),
            "daily": nights, "excluded_epoch_coadds": epochs, "contrast_60256_minus_60263": {
                "bands_nm": ["400-449", "450-499", "500-549", "550-599", "600-649", "650-700"],
                "delta_by_band": contrast.tolist(), "sum": float(contrast.sum())}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cache", type=Path)
    parser.add_argument("--fetch", action="store_true")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    result = replay(args.cache, args.fetch)
    if args.check:
        compare(json.loads((HERE / "boss-dr20-result.json").read_text()), result)
        print("PASS J0429 DR20: 5 daily pairs, 4 overlapping epoch products, native-pixel intervals")
    else:
        print(json.dumps(result, indent=2, allow_nan=False))
