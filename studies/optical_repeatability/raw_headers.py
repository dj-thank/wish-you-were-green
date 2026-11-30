"""Read the observatory's original exposure headers for all three J0343 pairs."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
from urllib.request import urlopen

from bs4 import BeautifulSoup
from astropy.io import fits

HERE = Path(__file__).resolve().parent
KEYS = ["OBJECT", "RA", "DEC", "MJD-OBS", "ESO OBS ID", "ESO TEL TARG ALPHA", "ESO TEL TARG DELTA"]


def read_header(name):
    url = "https://archive.eso.org/hdr?DpId=" + name.removesuffix(".fits")
    with urlopen(url, timeout=90) as response:
        page = BeautifulSoup(response.read(), "html.parser")
    header = {}
    for line in page.get_text().splitlines():
        key, sep, _ = line.partition("=")
        if sep and key.strip().removeprefix("HIERARCH ") in KEYS:
            card = fits.Card.fromstring(line.strip().ljust(80))
            header[card.keyword] = card.value
    if set(header) != set(KEYS):
        raise ValueError(f"incomplete ESO header: {name}")
    fields = json.dumps(header, sort_keys=True).encode()
    return name, {"url": url, "fields": header, "fields_sha256": hashlib.sha256(fields).hexdigest()}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("cache", type=Path)
    args = p.parse_args()
    src = json.loads((HERE / "sources.json").read_text())
    target = "WDJ034301.05-011401.58"
    names = []
    for pair in [src["sources"][target]] + src["repeat_eso"][target]:
        for arm in ("uvb", "vis"):
            hdr = fits.getheader(args.cache / pair[arm]["file"])
            names.extend(hdr[k] for k in hdr if k.startswith("PROV"))
    with ThreadPoolExecutor(max_workers=3) as pool:
        print(json.dumps(dict(pool.map(read_header, names)), indent=2, sort_keys=True))
