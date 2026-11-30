"""Measure paired optical continuum shapes from hash-pinned survey spectra."""
import argparse
import gzip
import hashlib
from itertools import product
import json
from pathlib import Path
import tarfile
import sys
from urllib.error import URLError
from urllib.request import Request, urlopen
from time import sleep
import shutil
import tempfile

from concurrent.futures import ThreadPoolExecutor
from astropy.coordinates import angular_separation

import colour
import numpy as np
from astropy.io import fits

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
import colour_pipeline as cie

# Equal 5 nm bins, on an air wavelength grid. No cuts on pixel flux sign.
EDGES = np.arange(360., 835., 5.)
W = (EDGES[1:] + EDGES[:-1]) / 2
OVERLAP = (W >= 540) & (W < 550)
JOIN = W < 545


def air(w):
    """Vacuum nm to standard air (Morton refractive index, optical range)."""
    s2 = (1000 / w) ** 2
    return w / (1 + 8.34254e-5 + .02406147 / (130 - s2) + .00015998 / (38.9 - s2))


def bins(w, flux, sigma, good):
    order = np.argsort(w)
    w, flux, sigma, good = (a[order] for a in (w, flux, sigma, good))
    good = good & np.isfinite(w + flux + sigma) & (sigma > 0)
    index = np.searchsorted(EDGES, w, side="right") - 1
    out = np.full((2, len(W)), np.nan)
    for i in range(len(W)):
        avail = index == i
        keep = avail & good
        if keep.sum() < 2 or keep.sum() < .5 * avail.sum():
            continue
        # Reject partial edge bins and large holes irrespective of nominal pixel count.
        support = w[keep]
        gap = np.diff(np.r_[EDGES[i], support, EDGES[i+1]])
        if gap.max() > 1.25:
            continue
        out[:, i] = np.mean(flux[keep]), np.linalg.norm(sigma[keep]) / keep.sum()
    return out


def offset_arcsec(ra, dec, mjd, target):
    years = (mjd - 57388.5) / 365.25
    alpha = target["ra"] + target["pmra"] * years / (3.6e6 * np.cos(np.deg2rad(target["dec"])))
    delta = target["dec"] + target["pmdec"] * years / 3.6e6
    return float(np.rad2deg(angular_separation(*np.deg2rad([alpha, delta, ra, dec]))) * 3600)


def epoch_series(cache, star, src, initial, astrometry):
    series = {"desi": [], "xshooter": []}
    for obs in src["desi_exposures"][star]:
        sp, members = desi(cache / initial["desi"]["file"], star, obs)
        row = {"observation": obs, "members": members}
        try:
            row["q"] = quantities(sp)["q"]
            row["window"] = line_window(sp)
        except ValueError as error:
            row["excluded"] = str(error)
        series["desi"].append(row)
    for pair in [initial] + src["repeat_eso"][star]:
        arms, ids = {}, {}
        for arm in ("uvb", "vis"):
            s = pair[arm]
            arms[arm], ids[arm] = eso(cache/s["file"], star, arm, s["obs_id"])
        if ids["uvb"]["ob_id"] != ids["vis"]["ob_id"] or abs(ids["uvb"]["mjd"]-ids["vis"]["mjd"])*86400 > 120:
            raise ValueError("unpaired X-shooter arms")
        row = {"products": ids}
        try:
            sp = np.where(JOIN, arms["uvb"], arms["vis"])
            row["q"] = quantities(sp)["q"]
            row["window"] = line_window(sp)
        except ValueError as error:
            row["excluded"] = str(error)
        for header in ids.values():
            header["offset_arcsec"] = offset_arcsec(header["ra"], header["dec"], header["mjd"], astrometry)
        if any(header["offset_arcsec"] > 10 for header in ids.values()):
            row["excluded"] = "pointing outside 10 arcsec of epoch-propagated Gaia target"
            if "q" in row:
                row["quarantined_q"] = row.pop("q")
                row.pop("window")
        series["xshooter"].append(row)
    ds = [r["q"] for r in series["desi"] if "q" in r]
    xs = [r["q"] for r in series["xshooter"] if "q" in r]
    series["all_epoch_delta_range"] = [min(xs)-max(ds), max(xs)-min(ds)]
    return series


def vacuum_bins(w, flux, err, mask):
    # Preserve the spectral integral when changing wavelength coordinates.
    wa = air(w)
    jacobian = np.gradient(w) / np.gradient(wa)
    return bins(wa, flux * jacobian, err * jacobian, mask)


def sdss(path):
    with fits.open(path) as h:
        d = h[1].data
        w = 10. ** d["loglam"].astype(float) / 10
        iv = d["ivar"].astype(float)
        return vacuum_bins(w, d["flux"], 1 / np.sqrt(np.where(iv > 0, iv, np.nan)),
                    (d["and_mask"] == 0) & (iv > 0)), {
            "files": [path.name], "exposures": [str(h[0].header[k]) for k in h[0].header
                                                if k.startswith("EXPID")],
            "plug_ra": h[0].header.get("PLUG_RA"), "plug_dec": h[0].header.get("PLUG_DEC")}


def desi(path, target, example):
    arms = []
    members = []
    stem = f"{target}_DESI_DR1_{example['NIGHT']}_{int(example['EXPOSURE']):08d}_{int(example['FIBER']):04d}"
    with tarfile.open(path) as tar:
        for arm in "brz":
            name = f"{stem}-{arm}.dat"
            with tar.extractfile(name) as f:
                w, flux, err, ivar, mask = np.loadtxt(f, unpack=True)
            arms.append(vacuum_bins(w/10, flux, err, (mask == 0) & (ivar > 0)))
            members.append(name)
    return np.where(W < 580, arms[0], np.where(W < 765, arms[1], arms[2])), members


def eso(path, target, arm, ob):
    with fits.open(path) as h:
        hdr = h[0].header
        if str(hdr["OBID1"]) != ob:
            raise ValueError("ESO archive and FITS observing-block identifiers disagree")
        if (hdr["OBJECT"], hdr["DISPELEM"], hdr["FLUXCAL"]) != (target, arm.upper(), "ABSOLUTE"):
            raise ValueError(f"unexpected ESO product: {path}")
        if h[1].columns["WAVE"].unit != "nm" or h[1].header["TUCD1"] != "em.wl;obs.atmos":
            raise ValueError("expected ESO air wavelengths in nm")
        if h[1].columns["FLUX"].unit != "erg.cm**(-2).s**(-1).angstrom**(-1)":
            raise ValueError("unexpected ESO flux density unit")
        d = h[1].data[0]
        return bins(d["WAVE"], d["FLUX"] * 1e17, d["ERR"] * 1e17, d["QUAL"] == 0), {
            "dataset": path.stem, "ob_id": ob, "slit_arcsec": hdr["ESO QC SLIT WIDTH"],
            "programme": hdr["PROG_ID"], "qcflag": hdr["QCFLAG"], "header_snr": hdr["SNR"],
            "ra": hdr["RA"], "dec": hdr["DEC"], "mjd": hdr["MJD-OBS"], "raw": [hdr[k] for k in hdr if k.startswith("PROV")]}


def quantities(spectrum):
    f, e = spectrum
    ok = np.isfinite(f + e)
    w, f, e = W[ok], f[ok], e[ok]
    if len(w) < 2 or w[0] > 382.5 or w[-1] < 777.5 or np.diff(w).max() > 15:
        raise ValueError("unsupported optical range or internal gap")
    m = cie.integrate_colour(10*w, f, 1/e**2, mask_sky=False)
    q = np.log(m["g_linear"] / m["r_linear"])
    # Linear uncertainty propagation of ln(G/R), conditional on independent pixels.
    cmf = np.array([np.interp(w, cie.CMF_W, v) for v in cie.CMF_V.T])
    channels = (cie.XYZ_TO_RGB @ cmf) * cie.trapezoid_weights(w)
    r, g = channels[:2] @ f
    dq = np.linalg.norm((channels[1]/g - channels[0]/r)*e)
    # Independent integration on 1 nm grid (colour-science CMFs and sRGB matrix).
    grid = np.arange(np.ceil(w[0]), np.floor(w[-1])+1)
    obs = colour.MSDS_CMFS["CIE 1931 2 Degree Standard Observer"]
    xyz = np.trapezoid(np.interp(grid, w, f)[:, None] * obs[grid], grid, axis=0)
    rgb = colour.XYZ_to_sRGB(xyz, apply_cctf_encoding=False)
    ranges = [(400,500), (500,600), (600,700)]
    return {"q": float(q), "sigma_q_pixels": float(dq), "q_check": float(np.log(rgb[1]/rgb[0])),
            "green_largest": m["green_dominant"], "u": m["u1960"], "v": m["v1960"],
            "n_bins": len(w), "min_nm": w[0], "max_nm": w[-1], "largest_step_nm": np.diff(w).max(),
            "median_bin_sn": [float(np.median((f/e)[(w>=a)&(w<b)])) for a,b in ranges]}


def measure_pair(cache, target, record):
    ds, members = desi(cache/record["desi"]["file"], target, record["desi"]["example"])
    arms, identity = {}, {}
    for arm in ("uvb","vis"):
        src = record[arm]
        arms[arm], identity[arm] = eso(cache/src["file"], target, arm, src["obs_id"])
    if record["uvb"]["obs_id"] != record["vis"]["obs_id"] or abs(identity["uvb"]["mjd"]-identity["vis"]["mjd"])*86400 > 120:
        raise ValueError("arm pair is from different observing blocks or integrations")
    uvb, vis = arms["uvb"], arms["vis"]
    overlap = OVERLAP & np.isfinite(uvb).all(axis=0) & np.isfinite(vis).all(axis=0)
    ds_metrics = quantities(ds)
    native = quantities(np.where(JOIN, uvb, vis))
    result = {"desi_members": members, "eso": identity, "desi": ds_metrics, "as_delivered": native}
    common = np.isfinite(ds).all(axis=0) & np.isfinite(np.where(JOIN, uvb, vis)).all(axis=0)
    common_ds = np.where(common, ds, np.nan)
    common_xs = np.where(common, np.where(JOIN, uvb, vis), np.nan)
    result["common_grid_delta_q"] = quantities(common_xs)["q"] - quantities(common_ds)["q"]
    result["window"] = {"desi": line_window(ds), "xshooter": line_window(np.where(JOIN, uvb, vis))}
    result["delta_q"] = native["q"]-ds_metrics["q"]
    result["sigma_delta_pixels"] = np.hypot(native["sigma_q_pixels"],ds_metrics["sigma_q_pixels"])
    result["overlap_bins"] = int(overlap.sum())
    result["overlap_matched"] = None
    if overlap.sum() == OVERLAP.sum():
        a, b = uvb[:,overlap], vis[:,overlap]
        fa, fb = a[0].sum(), b[0].sum()
        ea, eb = np.linalg.norm(a[1]), np.linalg.norm(b[1])
        result["overlap_sn"] = [float(fa/ea),float(fb/eb)]
        if fa > 3*ea and fb > 3*eb:
            ratio = fa/fb
            matched = quantities(np.where(JOIN, uvb, vis*ratio))
            z = 1.96
            denom = fb**2 - (z*eb)**2
            spread = z*np.sqrt(fb**2*ea**2 + fa**2*eb**2 - (z*ea*eb)**2)
            bounds = [(fa*fb + sign*spread)/denom for sign in (-1, 1)]
            delta_bounds = sorted(quantities(np.where(JOIN, uvb, vis*k))["q"]-ds_metrics["q"] for k in bounds)
            result["overlap_matched"] = {"vis_scale": ratio, "scale_interval_pixels": bounds, "delta_range_scale_only": delta_bounds,
                "sigma_scale_pixels": ratio*np.hypot(ea/fa,eb/fb), "q": matched["q"],
                "delta_q": matched["q"]-ds_metrics["q"]}
    return result


def anchored_control(path, photometry):
    with fits.open(path) as h:
        d = h[1].data
        w = 10. ** d["loglam"].astype(float)
        good = (d["and_mask"] == 0) & (d["ivar"] > 0) & np.isfinite(d["flux"])
        w, flux = w[good], d["flux"][good].astype(float)*1e-17
        err = 1e-17 / np.sqrt(d["ivar"][good].astype(float))
    variants = {}
    for system, prefix, eprefix in [("sdss", "s", "Ds"), ("panstarrs", "PS_", "DPS_")]:
        mags = [float(photometry[prefix+b]) for b in "gri"]
        errors = [float(photometry[eprefix+b]) for b in "gri"]
        try:
            fitted, info = cie.recalibrate_gri(w, flux, mags, errors, system)
        except ValueError as exc:
            variants[system] = {"status": str(exc)}
            continue
        tilt = info["cal_tilt_mag_per_1000A"]
        corr = 10 ** (-.4*(info["cal_offset_mag"] + tilt*(w-6200)/1000))
        out = quantities(vacuum_bins(w/10, fitted/1e-17, err*corr/1e-17, np.ones(len(w), bool)))
        residual = info["cal_max_residual_mag"]
        variants[system] = {"accepted_by_project_gate": residual < .15 and abs(tilt) < .25,
                            "tilt_mag_per_1000A": tilt, "max_residual_mag": residual,
                            "q": out["q"], "green_largest": out["green_largest"]}
        if variants[system]["accepted_by_project_gate"]:
            shifts = np.maximum(errors, .02)
            corners = []
            for signs in product((-1, 1), repeat=3):
                fc, ci = cie.recalibrate_gri(w, flux, mags + shifts*np.array(signs), errors, system)
                cc = 10 ** (-.4*(ci["cal_offset_mag"] + ci["cal_tilt_mag_per_1000A"]*(w-6200)/1000))
                metric = quantities(vacuum_bins(w/10, fc/1e-17, err*cc/1e-17, np.ones(len(w), bool)))
                corners.append(metric["q"])
            variants[system]["one_sigma_anchor_corner_q_range"] = [min(corners), max(corners)]
    return variants


def line_window(spectrum):
    # Descriptive intervention at fixed observed wavelengths. The straight line
    # between sidebands is a pseudo-continuum, not a photospheric atmosphere fit.
    f, e = spectrum
    left, right = (W >= 550) & (W < 565), (W >= 615) & (W < 630)
    band = (W >= 570) & (W < 610)
    if not np.isfinite(spectrum[:, left | right | band]).all():
        return None
    continuum = np.interp(W[band], [W[left].mean(), W[right].mean()], [f[left].mean(), f[right].mean()])
    if np.min(continuum) <= 0:
        return None
    patched = spectrum.copy()
    patched[0,band] = continuum
    wl = (W[right].mean()-W[band])/(W[right].mean()-W[left].mean())
    ec = np.hypot(wl.sum()*np.linalg.norm(e[left])/left.sum(),
                  (1-wl).sum()*np.linalg.norm(e[right])/right.sum())
    deficit_error = np.hypot(np.linalg.norm(e[band])/continuum.sum(),
                             f[band].sum()*ec/continuum.sum()**2)
    return {"sigma_deficit_pixels": float(deficit_error), "fractional_deficit": float(1-f[band].sum()/continuum.sum()),
            "q_with_window_replaced": quantities(patched)["q"]}


def checked_file(cache, src, fetch):
    path = cache / src["file"]
    if fetch and not path.exists():
        with tempfile.NamedTemporaryFile(dir=cache, delete=False) as f:
            tmp = Path(f.name)
        try:
            for attempt in range(4):
                url = src["url"]
                if attempt % 2 and url.startswith("https://dataportal.eso.org/dataPortal/file/"):
                    url += "?download=true"
                req = Request(url, headers={"User-Agent": "optical-repeatability/1.0"})
                try:
                    with urlopen(req, timeout=60) as response, tmp.open("wb") as out:
                        shutil.copyfileobj(response, out)
                    break
                except (URLError, TimeoutError) as exc:
                    if attempt == 3:
                        raise OSError(f"could not retrieve {path.name} from {src['url']}") from exc
                    sleep(2 ** attempt)
            if hashlib.sha256(tmp.read_bytes()).hexdigest() != src["sha256"]:
                raise ValueError(f"download checksum mismatch: {path.name}")
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)
    if hashlib.sha256(path.read_bytes()).hexdigest() != src["sha256"]:
        raise ValueError(f"checksum mismatch: {path.name}")


def candidate_margin():
    path = ROOT/"results/candidates/J0429-0354_DESI_panstarrs.npz"
    with np.load(path) as d:
        m = cie.integrate_colour(d["wavelength_angstrom"], d["flux_calibrated"], d["inverse_variance"])
    return float(np.log(m["g_linear"]/m["r_linear"]))


def measure(cache, fetch):
    src = json.loads((HERE/"sources.json").read_text())
    if fetch:
        cache.mkdir(exist_ok=True, parents=True)
    entries = [s for star in src["sources"].values() for s in star.values()] + src["positive"]
    entries += [s for visits in src["repeat_eso"].values() for pair in visits for s in pair.values()]
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda entry: checked_file(cache, entry, fetch), entries))
    astrometry = json.loads((HERE/"astrometry.json").read_text())["targets"]
    pairs = {}
    for name, initial in src["sources"].items():
        series = epoch_series(cache, name, src, initial, astrometry[name])
        first = next(r for r in series["xshooter"] if "q" in r)
        visit = next(v for v in [initial] + src["repeat_eso"][name]
                     if v["uvb"]["file"] == first["products"]["uvb"]["dataset"] + ".fits")
        pairs[name] = measure_pair(cache, name, {**initial, **visit})
        pairs[name]["epoch_series"] = series
    controls = {}
    for p in [cache/s["file"] for s in src["positive"]] + [ROOT/"sdss/raw/spec-5788-56255-0151.fits"]:
        spectrum, identity = sdss(p)
        controls[p.name] = dict(identity=identity, **quantities(spectrum))
        if p.name in {s["file"] for s in src["positive"]}:
            from dr19 import TARGETS
            _, ra, dec, pmra, pmdec = TARGETS["J1330"]
            identity["offset_arcsec"] = offset_arcsec(identity["plug_ra"], identity["plug_dec"],
                int(p.name.split("-")[2]), dict(ra=ra, dec=dec, pmra=pmra, pmdec=pmdec))
    with gzip.open(ROOT/"mwdd/manifest_enriched.json.gz", "rt") as file:
        phot = next(row["photometry"] for row in json.load(file) if row["source_id"] == "1666074615061406336")
    for entry in src["positive"]:
        controls[entry["file"]]["shared_anchor_fits"] = anchored_control(cache/entry["file"], phot)
    pub = cie.xyz_to_metrics([.332,.404,1-.332-.404])
    return {"J1330_published_xy_q": float(np.log(pub["g_linear"]/pub["r_linear"])), "J0429_ps1_q": candidate_margin(), "pairs": pairs, "controls": controls}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("cache", type=Path)
    p.add_argument("--fetch", action="store_true")
    p.add_argument("--check", action="store_true", help="compare against the recorded measurement")
    args = p.parse_args()
    output = measure(args.cache, args.fetch)
    if args.check:
        saved = json.loads((HERE/"result.json").read_text())
        compare(saved, output)
        print(f"PASS {len(output['pairs'])} pairs, {len(output['controls'])} controls and J0429 margin")
    else:
        print(json.dumps(output, indent=2, allow_nan=False))


def compare(a, b):
    if isinstance(a, dict):
        if set(a) != set(b):
            raise ValueError("different result keys")
        for k in a:
            compare(a[k], b[k])
    elif isinstance(a, list):
        if len(a) != len(b):
            raise ValueError("different result lengths")
        for x,y in zip(a,b):
            compare(x,y)
    elif isinstance(a, float):
        np.testing.assert_allclose(a,b,rtol=1e-6,atol=1e-8)
    elif a != b:
        raise ValueError(f"result changed: {a} versus {b}")


if __name__ == "__main__":
    main()
