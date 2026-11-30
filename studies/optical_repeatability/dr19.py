"""Scan the entire DR19/BOSS daily lite catalogue in bounded memory."""
import argparse
import gzip
import hashlib
import json
from pathlib import Path

import numpy as np
from astropy.io import fits

# Gaia DR3 at J2016.0 (ICRS degrees, pmRA*cos(dec) and pmDec in mas/yr).
TARGETS = {
    "J0429": ("3204436719718449280", 67.43628526183477, -3.9065060610064495, 2.6751907, -88.416214),
    "J0913": ("818833831355548928", 138.4021030032363, 44.56813161736343, 89.95619, -9.228721),
    "J1330": ("1666074615061406336", 202.50370269901552, 64.58981634418592, -110.63021, -23.299711),
}
SHA = "8dce7b389dabe7dcfb9416089749042820099ccfc4ce458ea327e0bcbafa9426"


def scan(path):
    with path.open("rb") as raw:
        if hashlib.file_digest(raw, "sha256").hexdigest() != SHA:
            raise ValueError("DR19 spAll-lite-v6_1_3 compressed file hash changed")
    matches = {name: [] for name in TARGETS}
    with gzip.open(path, "rb") as stream:
        fits.Header.fromfile(stream)
        hdr = fits.Header.fromfile(stream)
        dtype = fits.ColDefs([fits.Column(name=hdr[f"TTYPE{i}"], format=hdr[f"TFORM{i}"]) for i in range(1, hdr["TFIELDS"] + 1)]).dtype.newbyteorder(">")
        if dtype.itemsize != hdr["NAXIS1"]:
            raise ValueError("unexpected FITS binary table layout")
        for offset in range(0, hdr["NAXIS2"], 8192):
            count = min(8192, hdr["NAXIS2"] - offset)
            rows = np.frombuffer(stream.read(count * dtype.itemsize), dtype=dtype, count=count)
            years = (rows["MJD"] - 57388.5) / 365.25
            for name, (sid, ra, dec, pmra, pmdec) in TARGETS.items():
                cosdec = np.cos(np.deg2rad(dec))
                dra = (rows["FIBER_RA"] - ra) * cosdec * 3600 - pmra * years / 1000
                ddec = (rows["FIBER_DEC"] - dec) * 3600 - pmdec * years / 1000
                sep = np.hypot(dra, ddec)
                cat = np.hypot((rows["RACAT"] - ra) * cosdec * 3600, (rows["DECCAT"] - dec) * 3600)
                for i in np.flatnonzero((rows["GAIA_ID"] == int(sid)) | (sep < 5) | (cat < 5)):
                    r = rows[i]
                    matches[name].append(dict(field=int(r["FIELD"]), mjd=int(r["MJD"]),
                                              catalogid=str(r["CATALOGID"]), gaia_id=str(r["GAIA_ID"]),
                                              fiber_sep_arcsec=round(float(sep[i]), 4),
                                              catalog_sep_arcsec=round(float(cat[i]), 4)))
    return {"rows": hdr["NAXIS2"], "matches": matches}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("spall", type=Path)
    print(json.dumps(scan(p.parse_args().spall), indent=2))
