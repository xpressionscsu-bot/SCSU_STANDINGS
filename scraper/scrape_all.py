"""Runs the women's and men's scrapers and merges the results.

    python scraper/scrape_all.py            # writes site/data.json and site/stats.json
    python scraper/scrape_all.py --only data

data.json  = {"generated_at", "womens": {poll, standings, generated_at}, "mens": {...}}
stats.json = {"generated_at", "womens": {...}, "mens": {...}}

Each league is scraped by its own script (they keep their own "last good data" fallback). Before
each run the previous copy of that league is handed to the script, so a failed source keeps its
old numbers and is marked stale instead of disappearing.
"""
import argparse
import datetime as dt
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
LEAGUES = ("womens", "mens")
JOBS = {
    "data": {"script": "{lg}_scrape.py", "out": "data.json"},
    "stats": {"script": "{lg}_stats.py", "out": "stats.json"},
}


def now_iso():
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def load(path):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return {}


def strip_time(doc):
    return {k: v for k, v in doc.items() if k != "generated_at"}


def run_job(kind, site_dir, extra):
    job = JOBS[kind]
    out_path = Path(site_dir) / job["out"]
    old = load(out_path)
    merged, codes = {}, {}
    with tempfile.TemporaryDirectory() as tmp:
        for lg in LEAGUES:
            part = Path(tmp) / f"{lg}_{job['out']}"
            if isinstance(old.get(lg), dict) and old[lg]:
                part.write_text(json.dumps(old[lg]))
            cmd = [sys.executable, str(HERE / job["script"].format(lg=lg)), "--out", str(part), *extra]
            print(f"\n=== {kind}: {lg} ===", flush=True)
            codes[lg] = subprocess.run(cmd).returncode
            merged[lg] = load(part) or old.get(lg) or {}
    new = {lg: merged[lg] for lg in LEAGUES}
    if strip_time(new) != strip_time({lg: old.get(lg, {}) for lg in LEAGUES}):
        new = {"generated_at": now_iso(), **new}
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(new, indent=2, ensure_ascii=False) + "\n")
        print(f"\nwrote {out_path}")
    else:
        print(f"\n{out_path.name} unchanged")
    return codes, bool(old)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--site", default="site", help="folder that holds data.json and stats.json")
    ap.add_argument("--only", choices=list(JOBS), help="run only one of the two jobs")
    args = ap.parse_args()
    status = 0
    for kind in JOBS:
        if args.only and args.only != kind:
            continue
        codes, _ = run_job(kind, args.site, [])
        failed = [lg for lg, c in codes.items() if c]
        if failed:
            print(f"[{kind}] these leagues reported a problem: {failed}", file=sys.stderr)
        # The poll/standings job fails the run only if neither league produced anything;
        # the stats job never fails the run (the site keeps working without it).
        if kind == "data" and len(failed) == len(LEAGUES):
            status = 1
    return status


if __name__ == "__main__":
    sys.exit(main())
