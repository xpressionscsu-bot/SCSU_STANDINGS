"""St. Cloud State home schedule, all sports.

Reads each sport's schedule page on scsuhuskies.com (a Sidearm Sports site) and writes
site/schedule.json:

  {generated_at, source, status,
   sports: [{key, name, gender, slug, url, status, games: [...]}],
   home_games: [ ...every home game, all sports, sorted by date... ]}

Each game: {date "YYYY-MM-DD", time "7:07 PM" or null, sport, sport_key, gender, opponent, venue, city, home, conference}

A sport whose page cannot be read keeps its last good games and is marked stale.
"""
import argparse
import datetime as dt
import json
import re
import sys
import time
from pathlib import Path

import requests
from bs4 import BeautifulSoup

BASE = "https://scsuhuskies.com"
UA = "Mozilla/5.0 (compatible; HockeyBoard/1.0; personal project)"

# (key, display name, gender, URL slug).  Add or remove sports here.
SPORTS = [
    ("mens-ice-hockey", "Men's Hockey", "men", "mens-ice-hockey"),
    ("womens-ice-hockey", "Women's Hockey", "women", "womens-ice-hockey"),
    ("mens-basketball", "Men's Basketball", "men", "mens-basketball"),
    ("womens-basketball", "Women's Basketball", "women", "womens-basketball"),
    ("womens-volleyball", "Volleyball", "women", "womens-volleyball"),
    ("wrestling", "Wrestling", "men", "wrestling"),
    ("baseball", "Baseball", "men", "baseball"),
    ("softball", "Softball", "women", "softball"),
    ("mens-soccer", "Men's Soccer", "men", "msoccer"),
    ("womens-soccer", "Women's Soccer", "women", "womens-soccer"),
    ("mens-swimming", "Men's Swim & Dive", "men", "swimming-and-diving"),
    ("womens-swimming", "Women's Swim & Dive", "women", "womens-swimming-and-diving"),
    ("womens-tennis", "Women's Tennis", "women", "womens-tennis"),
    ("womens-track", "Women's Track & Field", "women", "womens-track-and-field"),
    ("mens-cross-country", "Men's Cross Country", "men", "mens-cross-country"),
    ("womens-cross-country", "Women's Cross Country", "women", "cross-country"),
    ("mens-golf", "Men's Golf", "men", "golf"),
    ("womens-golf", "Women's Golf", "women", "womens-golf"),
    ("nordic-skiing", "Nordic Skiing", "women", "nordic-skiing"),
]

MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def now_iso():
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def clean(s):
    return re.sub(r"\s+", " ", (s or "").replace("\xa0", " ")).strip()


def season_start_year(today=None):
    today = today or dt.date.today()
    return today.year if today.month >= 7 else today.year - 1


def parse_md(text, start_year):
    """'Dec 12 (Fri)' or 'Dec. 12' -> ISO date in the right year for a season starting `start_year`."""
    m = re.search(r"\b([A-Za-z]{3})[a-z]*\.?\s+(\d{1,2})\b(?:,?\s*(\d{4}))?", text or "")
    if not m or m.group(1).lower() not in MONTHS:
        return None
    month, day = MONTHS[m.group(1).lower()], int(m.group(2))
    year = int(m.group(3)) if m.group(3) else (start_year if month >= 7 else start_year + 1)
    try:
        return dt.date(year, month, day).isoformat()
    except ValueError:
        return None


def parse_time(text):
    m = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*([ap])\.?m\.?", text or "", re.I)
    if not m:
        return None
    return f"{int(m.group(1))}:{m.group(2) or '00'} {m.group(3).upper()}M"


def parse_html(html, start_year):
    """Sidearm 'sidearm-schedule-game' list items."""
    soup = BeautifulSoup(html, "html.parser")
    games = []
    for li in soup.select("li.sidearm-schedule-game, div.sidearm-schedule-game"):
        classes = " ".join(li.get("class", []))
        date_box = li.select_one(".sidearm-schedule-game-opponent-date")
        date_txt = clean(date_box.get_text(" ")) if date_box else clean(li.get_text(" "))
        date = parse_md(date_txt, start_year)
        if not date:
            continue
        name_el = li.select_one(".sidearm-schedule-game-opponent-name")
        opponent = clean(name_el.get_text(" ")) if name_el else ""
        if not opponent:
            continue
        loc_el = li.select_one(".sidearm-schedule-game-location")
        parts = [clean(x.get_text(" ")) for x in loc_el.select("span")] if loc_el else []
        parts = [x for x in parts if x] or ([clean(loc_el.get_text(" "))] if loc_el else [])
        # Sidearm lists the city first and the arena second
        venue = parts[-1] if parts else ""
        city = parts[0] if len(parts) > 1 else ""
        text_el = li.select_one(".sidearm-schedule-game-opponent-text")
        marker = clean(text_el.get_text(" ")).lower() if text_el else ""
        if "sidearm-schedule-home-game" in classes:
            home = True
        elif "sidearm-schedule-away-game" in classes or "sidearm-schedule-neutral-game" in classes:
            home = False
        else:
            home = marker.startswith("vs") if marker else None
        conf = "sidearm-schedule-game-conference" in classes or bool(li.select_one(".sidearm-schedule-game-conference-conference"))
        games.append({"date": date, "time": parse_time(date_txt), "opponent": opponent,
                      "venue": venue, "city": city, "home": home, "conference": conf})
    return games


def _flatten_ld(node):
    if isinstance(node, list):
        for n in node:
            yield from _flatten_ld(n)
    elif isinstance(node, dict):
        if "@graph" in node:
            yield from _flatten_ld(node["@graph"])
        yield node


def _name(x):
    if isinstance(x, dict):
        return clean(x.get("name", ""))
    return clean(x) if isinstance(x, str) else ""


def parse_jsonld(html):
    """schema.org SportsEvent blocks, which many Sidearm pages include."""
    soup = BeautifulSoup(html, "html.parser")
    games = []
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or "")
        except ValueError:
            continue
        for ev in _flatten_ld(data):
            if "Event" not in str(ev.get("@type", "")):
                continue
            start = str(ev.get("startDate", ""))
            m = re.match(r"(\d{4}-\d{2}-\d{2})(?:T(\d{2}):(\d{2}))?", start)
            if not m:
                continue
            tm = None
            if m.group(2) and (m.group(2), m.group(3)) != ("00", "00"):
                h = int(m.group(2))
                tm = f"{(h % 12) or 12}:{m.group(3)} {'PM' if h >= 12 else 'AM'}"
            home_t, away_t = _name(ev.get("homeTeam")), _name(ev.get("awayTeam"))
            if not (home_t or away_t):
                continue
            home = "cloud" in home_t.lower()
            opp = away_t if home else home_t
            loc = ev.get("location")
            venue, city = _name(loc), ""
            if isinstance(loc, dict) and isinstance(loc.get("address"), dict):
                a = loc["address"]
                city = ", ".join(x for x in (a.get("addressLocality"), a.get("addressRegion")) if x)
            games.append({"date": m.group(1), "time": tm, "opponent": opp, "venue": venue, "city": city,
                          "home": home, "conference": False})
    return games


def parse_schedule(html, start_year):
    games = parse_html(html, start_year)
    if not games:
        games = parse_jsonld(html)
    return games


def fetch(url, session):
    last = None
    for attempt in range(3):
        try:
            r = session.get(url, timeout=30)
            if r.status_code == 200 and len(r.text) > 2000:
                return r.text
            if r.status_code == 404:
                raise RuntimeError("schedule page not found (HTTP 404)")
            last = f"HTTP {r.status_code}"
        except requests.RequestException as exc:
            last = str(exc)
        time.sleep(2 * (attempt + 1))
    return fetch_browser(url, last)


def fetch_browser(url, why):
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            b = p.chromium.launch()
            page = b.new_context(user_agent=UA).new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
            try:
                page.wait_for_selector(".sidearm-schedule-game, script[type='application/ld+json']", timeout=15000)
            except Exception:
                pass
            html = page.content()
            b.close()
            return html
    except Exception as exc:
        raise RuntimeError(f"{why}; browser: {exc}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="site/schedule.json")
    ap.add_argument("--base", default=BASE)
    ap.add_argument("--season", type=int, help="year the season starts (default: this season)")
    a = ap.parse_args()
    out = Path(a.out)
    try:
        old = json.loads(out.read_text()) if out.exists() else {}
    except ValueError:
        old = {}
    old_by_key = {s["key"]: s for s in old.get("sports", [])}
    start_year = a.season or season_start_year()
    sess = requests.Session()
    sess.headers["User-Agent"] = UA

    sports, ok_count = [], 0
    for key, name, gender, slug in SPORTS:
        url = f"{a.base}/sports/{slug}/schedule"
        entry = {"key": key, "name": name, "gender": gender, "slug": slug, "url": url}
        try:
            games = parse_schedule(fetch(url, sess), start_year)
            if not games:
                raise ValueError("no games found on the page (the season may not be posted yet)")
            for g in games:
                g.update(sport=name, sport_key=key, gender=gender)
            games.sort(key=lambda g: (g["date"], g["time"] or ""))
            entry.update(status="ok", games=games)
            ok_count += 1
            print(f"[schedule] {name}: {len(games)} games, {sum(1 for g in games if g['home'])} home")
        except Exception as exc:  # keep the last good copy for this sport
            prev = old_by_key.get(key, {})
            entry.update(status="stale" if prev.get("games") else "error",
                         error=str(exc)[:200], games=prev.get("games", []))
            print(f"[schedule] {name}: {exc}", file=sys.stderr)
        sports.append(entry)

    home = sorted((g for s in sports for g in s["games"] if g.get("home")),
                  key=lambda g: (g["date"], g["time"] or "", g["sport"]))
    new = {"source": f"{a.base}/calendar", "status": "ok" if ok_count else "error",
           "sports": sports, "home_games": home}
    prev_core = {k: old.get(k) for k in new}
    if json.dumps(new, sort_keys=True) != json.dumps(prev_core, sort_keys=True):
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps({"generated_at": now_iso(), **new}, indent=2, ensure_ascii=False) + "\n")
        print(f"[schedule] wrote {out} ({len(home)} home games)")
    else:
        print("[schedule] unchanged")
    return 0 if ok_count else 1


if __name__ == "__main__":
    sys.exit(main())
