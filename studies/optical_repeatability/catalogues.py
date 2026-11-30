"""Search the two specified public spectrum catalogues around the three targets."""
import argparse
import csv
from io import StringIO
import json
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen

from dr19 import TARGETS


def query(url, params):
    url += "?" + urlencode(params)
    with urlopen(url, timeout=90) as response:
        body = response.read().decode("utf-8-sig")
    rows = list(csv.DictReader(StringIO(body.removeprefix("#Table1\n").removeprefix("#Table1\r\n"))))
    return {"url": url, "rows": rows, "header": body.splitlines()[int(body.startswith("#Table1"))]}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.parse_args()
    positions = [f"1=CONTAINS(POINT('ICRS',s_ra,s_dec),CIRCLE('ICRS',{ra},{dec},0.00555556))"
                 for _, ra, dec, _, _ in TARGETS.values()]
    adql = ("SELECT target_name,obs_id,obs_publisher_did,s_ra,s_dec,t_min FROM ivoa.ObsCore "
            "WHERE dataproduct_type='spectrum' AND em_min<0.0000006 AND em_max>0.0000005 AND ("
            + " OR ".join(positions) + ") ORDER BY t_min,obs_publisher_did")
    eso = query("https://archive.eso.org/tap_obs/sync",
                dict(REQUEST="doQuery", LANG="ADQL", FORMAT="csv", QUERY=adql))
    sql = Path(__file__).with_name("dr17.sql").read_text().strip()
    sdss = query("https://skyserver.sdss.org/dr17/SkyServerWS/SearchTools/SqlSearch",
                 dict(cmd=sql, format="csv"))
    if "obs_publisher_did" not in eso["header"].lower() or "fiberid" not in sdss["header"].lower():
        raise ValueError("unexpected catalogue response")
    print(json.dumps({"eso": eso, "dr17": sdss}, indent=2))
