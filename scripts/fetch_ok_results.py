#!/usr/bin/env python3
"""Fetch county- and precinct-level results from the Oklahoma ENR API
(https://results.okelections.gov/OKER) and convert them to OpenElections CSVs.

The OKER site is an Angular app backed by an API at .../OKERS/enrapi/. It can
export statewide, county-level and precinct-level results as CSV/XML, but only
with a Bearer token from its login endpoint. The username/password used here is
hard-coded in the site's own public JS bundle -- it is the same credential the
site sends in every visitor's browser, not a private one.

Caveats:
  - The AWS load balancer in front of the API serves 403 to requests without a
    browser-like User-Agent.
  - Extracts appear to exist only for elections currently loaded in the ENR
    system; older election dates return HTTP 500.

Usage:
    python3 scripts/fetch_ok_results.py 20261103
    python3 scripts/fetch_ok_results.py 20261103 --types CLCSV PLCSV --election primary
    python3 scripts/fetch_ok_results.py 20261103 --no-convert   # raw downloads only

Raw downloads land in raw/<elecdate>/; converted OpenElections CSVs are written
to <year>/<elecdate>__ok__<election>__county.csv and ..._precinct.csv.
"""

import argparse
import csv
import io
import os
import re
import sys
import zipfile
from collections import defaultdict

import requests

BASE = "https://results.okelections.gov/OKERS/enrapi/"
# The site's embedded app credential (public in the OKER main JS bundle).
LOGIN = {"Username": "appuser", "Password": "X098de!22k098Mgfd"}
USER_AGENT = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
              "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")

EXTRACT_TYPES = ["CSV", "XML", "CLCSV", "CLXML", "PLCSV", "PLXML"]
DEFAULT_TYPES = ["CLCSV", "PLCSV"]

# Oklahoma's 77 counties numbered 01-77 alphabetically; the first two digits of
# a 6-digit precinct code are the county number. Verified against the API by
# matching summed precinct votes to county totals on 2026-11-03.
COUNTY_NAMES = [
    "Adair", "Alfalfa", "Atoka", "Beaver", "Beckham", "Blaine", "Bryan",
    "Caddo", "Canadian", "Carter", "Cherokee", "Choctaw", "Cimarron",
    "Cleveland", "Coal", "Comanche", "Cotton", "Craig", "Creek", "Custer",
    "Delaware", "Dewey", "Ellis", "Garfield", "Garvin", "Grady", "Grant",
    "Greer", "Harmon", "Harper", "Haskell", "Hughes", "Jackson", "Jefferson",
    "Johnston", "Kay", "Kingfisher", "Kiowa", "Latimer", "Leflore", "Lincoln",
    "Logan", "Love", "Mcclain", "Mccurtain", "Mcintosh", "Major", "Marshall",
    "Mayes", "Murray", "Muskogee", "Noble", "Nowata", "Okfuskee", "Oklahoma",
    "Okmulgee", "Osage", "Ottawa", "Pawnee", "Payne", "Pittsburg", "Pontotoc",
    "Pottawatomie", "Pushmataha", "Roger Mills", "Rogers", "Seminole",
    "Sequoyah", "Stephens", "Texas", "Tillman", "Tulsa", "Wagoner",
    "Washington", "Washita", "Woods", "Woodward",
]

COUNTY_FIELDS = ["county", "office", "district", "candidate", "party",
                 "absentee_mail", "early_voting", "election_day", "votes"]
PRECINCT_FIELDS = ["county", "precinct", "office", "district", "candidate",
                   "party", "absentee_mail", "early_voting", "election_day", "votes"]


def login():
    """Authenticate the way the OKER app does and return the Bearer token."""
    r = requests.put(BASE + "login/", json=LOGIN, headers={"User-Agent": USER_AGENT})
    r.raise_for_status()
    token = r.text.strip().strip('"')
    if token.startswith("N") or not token:
        sys.exit("Login failed; API rejected the app credential.")
    return token


def fetch_extracts(elecdate, types, token, outdir):
    os.makedirs(outdir, exist_ok=True)
    headers = {"User-Agent": USER_AGENT, "Authorization": "Bearer " + token}
    for t in types:
        url = BASE + "GetExtract/" + t + "/" + elecdate
        r = requests.get(url, headers=headers)
        if r.status_code != 200:
            sys.exit("Download of %s failed: HTTP %d\n%s" % (t, r.status_code, r.text[:200]))
        disposition = r.headers.get("Content-Disposition", "")
        name = re.search(r'filename="?([^";]+)"?', disposition)
        name = name.group(1) if name else elecdate + "_" + t
        path = os.path.join(outdir, name)
        with open(path, "wb") as f:
            f.write(r.content)
        if path.endswith(".zip"):
            zipfile.ZipFile(io.BytesIO(r.content)).extractall(outdir)
            os.remove(path)
        print("saved %s" % outdir + os.sep + name)
    return outdir


def clean_text(s):
    return re.sub(r"\s+", " ", (s or "").replace('"', "")).strip()


def parse_office(race_description):
    """Map a raw race description to (office, district).

    Known statewide offices get the clean names used elsewhere in this repo
    (see e.g. 2018/20181106__ok__general__county.csv). Everything else keeps
    its raw description with the district left empty, matching how the 2020
    files treated municipal, judicial and question races.
    """
    d = clean_text(race_description)
    u = d.upper()

    term = r"(?: \(UNEXPIRED TERM\))?$"
    term_tag = " (Unexpired Term)" if "UNEXPIRED TERM" in u else ""
    m = re.match(r"(?:FOR )?STATE SENAT(?:E|OR)(?: DISTRICT)?\s+(\d+)" + term, u)
    if m:
        return "State Senate" + term_tag, m.group(1)
    m = re.match(r"(?:FOR )?STATE REPRESENTATIVE(?: DISTRICT)?\s+(\d+)" + term, u)
    if m:
        return "State House" + term_tag, m.group(1)
    m = re.match(r"(?:FOR )?UNITED STATES REPRESENTATIVE.*?(\d+)$", u)
    if m:
        return "U.S. House", str(int(m.group(1)))
    if re.match(r"(?:FOR )?UNITED STATES SENATOR|U\.?S\.? SENATE", u):
        return "U.S. Senate", ""
    if re.match(r"(?:FOR )?PRESIDENT(IAL)?( AND VICE PRESIDENT)?( ELECTORS)?$", u):
        return "President", ""

    known = {
        "FOR GOVERNOR": "Governor",
        "FOR ATTORNEY GENERAL": "Attorney General",
        "FOR COMMISSIONER OF LABOR": "Commissioner of Labor",
        "FOR CORPORATION COMMISSIONER": "Corporation Commissioner",
        "FOR INSURANCE COMMISSIONER": "Insurance Commissioner",
        "FOR LIEUTENANT GOVERNOR": "Lieutenant Governor",
        "FOR STATE AUDITOR": "State Auditor",
        "FOR STATE AUDITOR AND INSPECTOR": "State Auditor",
        "FOR STATE TREASURER": "State Treasurer",
        "FOR SUPERINTENDENT OF PUBLIC INSTRUCTION":
            "Superintendent of Public Instruction",
        "FOR SECRETARY OF STATE": "Secretary of State",
    }
    if u in known:
        return known[u], ""
    return d, ""


def read_extract_csv(path):
    with open(path, newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            # files carry a stray trailing empty column
            yield {k: clean_text(v) for k, v in row.items() if k}


def rows_to_oe(rows, level, elecdate):
    """Convert raw extract rows to OpenElections-style dicts.

    level: 'county' or 'precinct'
    """
    precinct_cols = ("precinct", "entity_description") if level == "precinct" \
        else ("county", "entity_description")
    out = []
    for r in rows:
        rec = {k: "" for k in (PRECINCT_FIELDS if level == "precinct" else COUNTY_FIELDS)}
        rec["_race_number"] = r.get("race_number", "")
        rec["absentee_mail"] = r.get("cand_absmail_votes", "")
        rec["early_voting"] = r.get("cand_early_votes", "")
        rec["election_day"] = r.get("cand_elecday_votes", "")
        rec["votes"] = r.get("cand_tot_votes", "")
        rec["candidate"] = clean_text(r.get("cand_name", ""))
        rec["party"] = r.get("cand_party", "")
        rec["office"], rec["district"] = parse_office(r.get("race_description", ""))
        if level == "precinct":
            rec["precinct"] = clean_text(r.get(precinct_cols[0], ""))
            code = rec["precinct"][:2]
            n = int(code) - 1 if code.isdigit() and 1 <= int(code) <= 77 else None
            rec["county"] = COUNTY_NAMES[n] if n is not None else ""
        else:
            county = clean_text(r.get(precinct_cols[0], ""))
            if county.upper().endswith(" COUNTY"):
                county = county[:-7]
            rec["county"] = county.upper()
        out.append(rec)
    return out


def disambiguate(rows):
    """Make office names unique within a county when two ENR races share one
    description.

    The raw extract occasionally lists distinct races (e.g. a city's two
    identically-described ballot propositions) that differ only by race
    number. When two race numbers in the same county map to the same
    office/district and share candidate names, append " (Race <n>)" so each
    race keeps its own rows (and the data passes duplicate checks).
    """
    groups = defaultdict(lambda: defaultdict(set))  # key -> race_number -> candidates
    for r in rows:
        groups[(r["county"], r["office"], r["district"])][r["_race_number"]].add(r["candidate"])
    suffix = {}
    for key, races in groups.items():
        if len(races) < 2:
            continue
        cands = list(races.values())
        if any(a & b for i, a in enumerate(cands) for b in cands[i + 1:]):
            for race in sorted(races):
                suffix[(key[0], key[1], key[2], race)] = " (Race %d)" % int(race)
    for r in rows:
        tag = suffix.get((r["county"], r["office"], r["district"], r["_race_number"]))
        if tag:
            r["office"] += tag
        del r["_race_number"]
    return rows


def convert(elecdate, election, rawdir, year_dir):
    county_src = os.path.join(rawdir, elecdate + "_CountyResults.csv")
    precinct_src = os.path.join(rawdir, elecdate + "_PrecinctResults.csv")
    if not os.path.exists(county_src) or not os.path.exists(precinct_src):
        sys.exit("Raw extracts not found in %s (need %s and %s)"
                 % (rawdir, os.path.basename(county_src), os.path.basename(precinct_src)))

    os.makedirs(year_dir, exist_ok=True)
    for src, level in ((county_src, "county"), (precinct_src, "precinct")):
        rows = disambiguate(rows_to_oe(read_extract_csv(src), level, elecdate))
        fields = COUNTY_FIELDS if level == "county" else PRECINCT_FIELDS
        dest = os.path.join(year_dir, "%s__ok__%s__%s.csv" % (elecdate, election, level))
        with open(dest, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
        print("wrote %s (%d rows)" % (dest, len(rows)))


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("elecdate", help="election date as YYYYMMDD, e.g. 20261103")
    ap.add_argument("--types", nargs="+", default=DEFAULT_TYPES,
                    choices=EXTRACT_TYPES, help="extract types to download (default: CLCSV PLCSV)")
    ap.add_argument("--election", default="general", help="election label for output filenames (general/primary/special)")
    ap.add_argument("--out", default=None, help="raw download directory (default: raw/<elecdate>)")
    ap.add_argument("--dest", default=None, help="output directory for converted CSVs (default: <year>/)")
    ap.add_argument("--no-convert", action="store_true", help="download raw extracts only")
    args = ap.parse_args()

    if not re.match(r"^\d{8}$", args.elecdate):
        sys.exit("elecdate must be YYYYMMDD")

    token = login()
    outdir = args.out or os.path.join("raw", args.elecdate)
    fetch_extracts(args.elecdate, args.types, token, outdir)
    if not args.no_convert:
        dest = args.dest or ("%s" % args.elecdate[:4])
        convert(args.elecdate, args.election, outdir, dest)


if __name__ == "__main__":
    main()
