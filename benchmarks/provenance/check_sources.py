"""Compare the frozen archive metadata with hash-verified sources (Python + astropy)."""
import argparse
import csv
import gzip
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
from urllib.request import urlopen

from astropy.io import fits

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1]


def checked_files(cache, fetch):
    specs = json.loads((HERE / "sources.json").read_text())["inputs"]
    for name, spec in specs.items():
        path = cache / name
        if fetch and not path.exists():
            with tempfile.NamedTemporaryFile(dir=cache, delete=False) as tmp:
                temporary = Path(tmp.name)
            try:
                with urlopen(spec["url"], timeout=120) as response, temporary.open("wb") as out:
                    shutil.copyfileobj(response, out)
                verify_hash(temporary, spec["sha256"])
                temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)
        verify_hash(path, spec["sha256"])


def verify_hash(path, expected):
    with path.open("rb") as file:
        digest = hashlib.file_digest(file, "sha256").hexdigest()
    if digest != expected:
        raise ValueError(f"{path.name}: expected {expected}, received {digest}")


def select(row, keys):
    return {key: row[key] for key in keys.split()}


def archive_projection(cache, cases):
    targets = {case["target"] for case in cases if case["source"] != "j0913"}
    by_star = {target: [] for target in targets}
    with gzip.open(cache / "warwick.csv.gz", "rt", newline="") as file:
        for row in csv.DictReader(file):
            if row["WDJname"] in targets:
                by_star[row["WDJname"]].append(select(row, "NIGHT EXPOSURE FIBER TARGETID"))
    records = {}
    for target, exposures in by_star.items():
        # One example per source is sufficient to identify the compared products.
        first = min(exposures, key=lambda row: int(row["EXPOSURE"]))
        records[target] = {"desi": first, "warwick_exposure_count": len(exposures)}

    with (cache / "eso.csv").open(newline="") as file:
        for row in csv.DictReader(file):  # ADQL orders by object, dp_id
            record = records[row["object"]]
            record.setdefault("xshooter", select(row, "dp_id ob_id prog_id date_obs exposure ra dec"))
            record["eso_raw_file_count"] = record.get("eso_raw_file_count", 0) + 1

    target = next(case["target"] for case in cases if case["source"] == "warwick_target")
    with fits.open(cache / "cframe-b1-00122747.fits.gz") as hdus:
        header = hdus[0].header
        fibre = int(records[target]["desi"]["FIBER"])
        rows = hdus["FIBERMAP"].data
        row, = rows[rows["FIBER"] == fibre]
        records[target]["original_desi"] = {
            "NIGHT": str(header["NIGHT"]), "EXPOSURE": str(header["EXPID"]),
            "FIBER": str(row["FIBER"]), "TARGETID": str(row["TARGETID"]),
        }
        records[target]["desi_frame"] = {"camera": header["CAMERA"], "tile": int(header["TILEID"])}

    with (PROJECT / "results/candidates/validated_colours.csv").open(newline="") as file:
        rows = [r for r in csv.DictReader(file)
                if r["candidate"] == "J0913+4434" and r["cal_system"] == "panstarrs"]
    records["J0913+4434"] = {"products": [
        select(row, "source_id kind cal_system source_url raw_sha256 duv") for row in rows]}
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cache", type=Path, help="directory containing the three named source files")
    parser.add_argument("--fetch", action="store_true", help="download missing source files into cache")
    args = parser.parse_args()
    if args.fetch:
        args.cache.mkdir(parents=True, exist_ok=True)
    checked_files(args.cache, args.fetch)
    cases = json.loads((HERE / "cases.json").read_text())
    actual = archive_projection(args.cache, cases)
    if actual != json.loads((HERE / "archive.json").read_text()):
        sys.exit("FAIL: archive projection differs from archive.json")
    print(f"PASS: 3 source hashes and {len(actual)} target metadata projections")


if __name__ == "__main__":
    main()
