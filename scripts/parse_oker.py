#!/usr/bin/env python3
"""Parse Oklahoma ENR extract zips into OpenElections CSVs.

Takes the CountyResults_csv.zip / PrecinctResults_csv.zip files downloaded
from https://results.okelections.gov/OKER (download menu) and writes
OpenElections-style CSVs:

    <year>/<elecdate>__ok__<election>__county.csv
    <year>/<elecdate>__ok__<election>__precinct.csv

Column conventions match the existing files in this repo, e.g.
2020/20201103__ok__general__precinct.csv. County names come from the
county extract (title-cased); in the precinct extract, counties are
identified by the first two digits of the 6-digit precinct code
(Oklahoma counties are numbered 01-77 alphabetically -- see
COUNTY_NAMES in fetch_ok_results.py, which was verified against the
API's own county totals).

Usage:
    python3 scripts/parse_oker.py 20261103
    python3 scripts/parse_oker.py 20261103 --election primary
    python3 scripts/parse_oker.py 20261103 --zips-dir /path/to/dir --dest 2026

By default the zips are looked for in the repo root and raw extracts are
unpacked to raw/<elecdate>/.
"""

import argparse
import io
import os
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fetch_ok_results import convert  # noqa: E402

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def extract_zips(elecdate, zips_dir, rawdir):
    os.makedirs(rawdir, exist_ok=True)
    found = []
    for level, stem in (("county", "CountyResults_csv.zip"),
                        ("precinct", "PrecinctResults_csv.zip")):
        src = os.path.join(zips_dir, elecdate + "_" + stem)
        if not os.path.exists(src):
            sys.exit("Missing %s (looked in %s)" % (elecdate + "_" + stem, zips_dir))
        with zipfile.ZipFile(src) as z:
            z.extractall(rawdir)
        found.append(level)
    return found


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("elecdate", help="election date as YYYYMMDD, e.g. 20261103")
    ap.add_argument("--election", default="general",
                    help="election label for output filenames (general/primary/special)")
    ap.add_argument("--zips-dir", default=REPO_ROOT,
                    help="directory holding the extract zips (default: repo root)")
    ap.add_argument("--dest", default=None,
                    help="output directory for converted CSVs (default: <year>/)")
    ap.add_argument("--raw-dir", default=None,
                    help="directory for unzipped extracts (default: raw/<elecdate>)")
    args = ap.parse_args()

    if not args.elecdate.isdigit() or len(args.elecdate) != 8:
        sys.exit("elecdate must be YYYYMMDD")

    rawdir = args.raw_dir or os.path.join(REPO_ROOT, "raw", args.elecdate)
    extract_zips(args.elecdate, args.zips_dir, rawdir)
    dest = args.dest or os.path.join(REPO_ROOT, args.elecdate[:4])
    convert(args.elecdate, args.election, rawdir, dest)


if __name__ == "__main__":
    main()
