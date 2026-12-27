"""St. Cloud State home schedule, all sports.

Reads the composite calendar on scsuhuskies.com/calendar (every sport on one page) in a headless
browser and writes site/schedule.json:

  {generated_at, source, status,
   sports: [{key, name, gender, slug, url, status, games: [...]}],
   home_games: [ ...every home game, all sports, sorted by date... ]}

Each game: {date "YYYY-MM-DD", time "7:07 PM" or null, sport, sport_key, gender, opponent, venue, city, home, conference}

If the calendar cannot be read, the last good file is kept and marked stale.
If it loads but nothing can be parsed, the start of the page text is printed in the log so the parser can be adjusted.
"""
import argparse
import datetime as dt
import json
import os
import re
import sys
import time
from pathlib import Path

import requests
from bs4 import BeautifulSoup

BASE = "https://scsuhuskies.com"
UA = "Mozilla/5.0 (compatible; HockeyBoard/1.0; personal project)"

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

# Calendar codes as scsuhuskies.com prints them -> (key, name, gender). Unknown codes are kept
# and shown under the code itself, so a sport is never silently dropped.
CODES = {
    "MHOCKEY": ("mens-ice-hockey", "Men's Hockey", "men"), "WHOCKEY": ("womens-ice-hockey", "Women's Hockey", "women"),
    "MBB": ("mens-basketball", "Men's Basketball", "men"), "WBB": ("womens-basketball", "Women's Basketball", "women"),
    "WREST": ("wrestling", "Wrestling", "men"), "WRES": ("wrestling", "Wrestling", "men"), "WRESTLING": ("wrestling", "Wrestling", "men"),
    "VB": ("volleyball", "Volleyball", "women"), "WVB": ("volleyball", "Volleyball", "women"), "VOLLEYBALL": ("volleyball", "Volleyball", "women"),
    "SB": ("softball", "Softball", "women"), "SOFT": ("softball", "Softball", "women"), "SOFTBALL": ("softball", "Softball", "women"),
    "BASE": ("baseball", "Baseball", "men"), "BSB": ("baseball", "Baseball", "men"), "BASEBALL": ("baseball", "Baseball", "men"),
    "MSOC": ("mens-soccer", "Men's Soccer", "men"), "WSOC": ("womens-soccer", "Women's Soccer", "women"),
    "MSWIM": ("mens-swimming", "Men's Swim & Dive", "men"), "WSWIM": ("womens-swimming", "Women's Swim & Dive", "women"),
    "MSD": ("mens-swimming", "Men's Swim & Dive", "men"), "WSD": ("womens-swimming", "Women's Swim & Dive", "women"),
    "WTEN": ("womens-tennis", "Women's Tennis", "women"), "WTENNIS": ("womens-tennis", "Women's Tennis", "women"),
    "WTF": ("womens-track", "Women's Track & Field", "women"), "WTRACK": ("womens-track", "Women's Track & Field", "women"),
    "MXC": ("mens-cross-country", "Men's Cross Country", "men"), "WXC": ("womens-cross-country", "Women's Cross Country", "women"),
    "MGOLF": ("mens-golf", "Men's Golf", "men"), "WGOLF": ("womens-golf", "Women's Golf", "women"),
    "NORDIC": ("nordic-skiing", "Nordic Skiing", "women"), "WNORDIC": ("nordic-skiing", "Nordic Skiing", "women"),
}
# Home venue by sport. The calendar page does not print venues, so these are filled in here.
# Edit freely; a sport that is not listed simply shows no venue.
VENUES = {
    "mens-ice-hockey": "Herb Brooks National Hockey Center", "womens-ice-hockey": "Herb Brooks National Hockey Center",
    "mens-basketball": "Halenbeck Hall", "womens-basketball": "Halenbeck Hall",
    "volleyball": "Halenbeck Hall", "wrestling": "Halenbeck Hall",
}
HOME_CITY = "St. Cloud, Minn."

DATE_RE = re.compile(r"\b(\d{2})\.(\d{2})\.(\d{2})\b")

ROWS_JS = """() => {
  const re = /\\b\\d{2}\\.\\d{2}\\.\\d{2}\\b/g;
  const count = el => ((el.innerText || '').match(re) || []).length;
  const one = new Set();
  for (const el of document.body.querySelectorAll('*')) { if (count(el) === 1) one.add(el); }
  const rows = [];
  for (const el of one) { if (!one.has(el.parentElement)) rows.push(el.innerText); }
  return rows;
}"""


DIAG_JS = """() => {
  const out = [];
  out.push('TITLE: ' + document.title);
  const txt = e => (e.innerText || e.textContent || '').replace(/\\s+/g, ' ').trim();
  // 1) the month grid: find a day cell that lists events and print its HTML
  const leaf = [...document.querySelectorAll('*')].filter(e => e.children.length === 0 && /^\\s*(MHOCKEY|WHOCKEY|MBB|WBB|WREST)\\s*$/.test(e.textContent || ''));
  out.push('SPORT-CODE LEAVES FOUND: ' + leaf.length);
  const inGrid = leaf.filter(e => !e.closest('.swiper, .c-scoreboard__item'));
  out.push('OF THOSE OUTSIDE THE SCOREBOARD CAROUSEL: ' + inGrid.length);
  const hit = inGrid[0];
  if (hit) {
    let n = hit;
    for (let i = 0; i < 8 && n.parentElement; i++) { n = n.parentElement; if (/event/i.test(txt(n)) && txt(n).length < 200) break; }
    out.push('DAY CELL HTML:\\n' + n.outerHTML.slice(0, 3500));
  }
  // 2) the month navigation arrows
  const nav = [...document.querySelectorAll('a, button, [role=button]')].filter(e => /[«»‹›<>]|prev|next/i.test(txt(e) + ' ' + (e.getAttribute('aria-label') || '')) && txt(e).length < 30);
  out.push('NAV CONTROLS:\\n' + nav.slice(0, 8).map(e => e.outerHTML.slice(0, 300)).join('\\n'));
  out.push('VISIBLE TEXT AROUND THE GRID: ' + (document.body.innerText || '').split('\\n').filter(s => /20\\d\\d|Events?|Sun|Mon|List|Grid|View/.test(s)).slice(0, 25).join(' | '));
  return out.join('\\n\\n');
}"""


def code_info(code):
    code = code.upper()
    if code in CODES:
        return CODES[code]
    return (code.lower(), code.title(), "")


def parse_calendar_row(text):
    """One event row of visible text -> game dict, or None."""
    flat = clean(text.replace("\n", " | "))
    m = re.search(r"([A-Z][A-Z0-9]{1,11})\W+" + DATE_RE.pattern, flat)
    if not m:
        return None
    code, mm, dd, yy = m.group(1), int(m.group(2)), int(m.group(3)), int(m.group(4))
    try:
        date = dt.date(2000 + yy, mm, dd).isoformat()
    except ValueError:
        return None
    after = flat[m.end():]
    opp_m = re.search(r"\b(vs\.?|at)\b\s*(?:\|\s*)?([^|]+)", after, re.I)
    if not opp_m:
        return None
    opponent = clean(opp_m.group(2))
    opponent = re.sub(r"\s+\d+$", "", opponent)                    # trailing score
    opponent = re.sub(r"^#\d+\s+", "", opponent)                    # ranking prefix
    opponent = re.sub(r"\s*(Final|Postponed|Cancelled|Canceled).*$", "", opponent, flags=re.I).strip()
    if not opponent:
        return None
    key, name, gender = code_info(code)
    home = opp_m.group(1).lower().startswith("vs")
    return {"date": date, "time": parse_time(after), "opponent": opponent,
            "venue": VENUES.get(key, "") if home else "", "city": HOME_CITY if home and VENUES.get(key) else "",
            "home": home, "conference": False,
            "sport": name, "sport_key": key, "gender": gender, "final": bool(re.search(r"\bFinal\b", after))}


# ---------------------------------------------------------------- calendar API
# The calendar page loads its events from  /api/v2/Calendar/previews/from/M-D-YYYY/to/M-D-YYYY
# as [{"date": ..., "events": [{id, date, sport:{title}, opponent..., ...}]}]. Reading that
# directly gives every game, with no clicking through months.

def _walk(obj):
    """Yield (lowercase key, value) for every key in a nested JSON object."""
    stack = [obj]
    while stack:
        cur = stack.pop(0)
        if isinstance(cur, dict):
            for k, v in cur.items():
                yield str(k).lower(), v
                if isinstance(v, (dict, list)):
                    stack.append(v)
        elif isinstance(cur, list):
            stack.extend(x for x in cur if isinstance(x, (dict, list)))


def _find(obj, *names):
    for k, v in _walk(obj):
        if k in names and v not in (None, "", [], {}):
            return v
    return None


def _text(v):
    if isinstance(v, dict):
        for k in ("title", "name", "displayname", "fullname", "shortname", "school"):
            for kk, vv in v.items():
                if str(kk).lower() == k and isinstance(vv, str) and vv.strip():
                    return clean(vv)
        return ""
    return clean(v) if isinstance(v, str) else ""


def _home_flag(ev):
    """True / False / None from whichever home-away field the event carries."""
    for key in ("locationindicator", "homeaway", "home_away", "athome", "ishome", "home", "atvs", "vsat", "indicator"):
        v = _find(ev, key)
        if v is None:
            continue
        if isinstance(v, bool):
            return v
        s = str(v).strip().lower()
        if s in ("h", "home", "vs", "vs.", "true", "1"):
            return True
        if s in ("a", "away", "at", "false", "0"):
            return False
        if s in ("n", "neutral"):
            return False
    opp = _find(ev, "opponent")
    label = (opp.get("title") if isinstance(opp, dict) else opp) or ""
    low = str(label).strip().lower()
    if low.startswith("vs"):
        return True
    if low.startswith("at "):
        return False
    return None


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")


def parse_api_event(ev):
    when = str(ev.get("date") or _find(ev, "startdate", "start") or "")
    m = re.match(r"(\d{4}-\d{2}-\d{2})(?:[T ](\d{2}):(\d{2}))?", when)
    if not m:
        return None
    tm = None
    if m.group(2) and (m.group(2), m.group(3)) != ("00", "00"):
        h = int(m.group(2))
        tm = f"{(h % 12) or 12}:{m.group(3)} {'PM' if h >= 12 else 'AM'}"
    sport = ev.get("sport")
    sport_name = _text(sport) or clean(str(sport or "")) or "Other"
    opp = _find(ev, "opponent")
    opponent = _text(opp) or (clean(opp) if isinstance(opp, str) else "")
    opponent = re.sub(r"^(vs\.?|at)\s+", "", opponent, flags=re.I).strip()
    if not opponent:
        opponent = clean(str(ev.get("name") or ev.get("title") or _find(ev, "eventname") or ""))
    if not opponent:
        return None
    home = _home_flag(ev)
    loc = _find(ev, "location", "venue", "facility", "site")
    venue = _text(loc) if isinstance(loc, dict) else clean(loc) if isinstance(loc, str) else ""
    key = slug(sport_name)
    name_key = next((v for v in CODES.values() if v[1].lower() == sport_name.lower()), None)
    if name_key:
        key = name_key[0]
    state = str(ev.get("gameStateDisplay") or "")
    return {"date": m.group(1), "time": tm, "opponent": opponent,
            "venue": venue or (VENUES.get(key, "") if home else ""),
            "city": HOME_CITY if home and (venue or VENUES.get(key)) else "",
            "home": bool(home), "home_known": home is not None,
            "conference": bool(_find(ev, "isconference", "conference") is True),
            "sport": sport_name, "sport_key": key,
            "gender": "women" if "women" in sport_name.lower() else "men" if "men" in sport_name.lower() else "",
            "final": state.upper() == "GAMECOMPLETE", "id": ev.get("id")}


def fetch_api_games(context, base, days=300, chunk=30):
    """Ask the calendar API for today .. today+days in month-sized pieces."""
    today = dt.date.today()
    seen, games, sample, raw = set(), [], [], 0
    start = today - dt.timedelta(days=3)
    end = today + dt.timedelta(days=days)
    while start <= end:
        stop = min(start + dt.timedelta(days=chunk), end)
        url = f"{base}/api/v2/Calendar/previews/from/{start.month}-{start.day}-{start.year}/to/{stop.month}-{stop.day}-{stop.year}"
        try:
            resp = context.request.get(url, headers={"Accept": "application/json"}, timeout=30000)
            days_list = resp.json() if resp.ok else []
        except Exception as exc:
            print(f"[schedule] calendar API request failed ({url[-40:]}): {exc}", file=sys.stderr)
            days_list = []
        for day in days_list if isinstance(days_list, list) else []:
            for ev in (day or {}).get("events") or []:
                raw += 1
                if len(sample) < 2:
                    sample.append(ev)
                g = parse_api_event(ev)
                k = g and (g["id"] or (g["date"], g["sport_key"], g["opponent"]))
                if g and k not in seen:
                    seen.add(k)
                    games.append(g)
        start = stop + dt.timedelta(days=1)
    return games, sample, raw


def collect_rows(page):
    return page.evaluate(ROWS_JS)


MORE_RE = re.compile(r"^\s*(next|›|»|>|(load|show|view|see)\s+more( events| games)?)\s*(month|week)?\s*$", re.I)


BASE_FOR_API = [BASE]


def scrape_calendar(url, max_clicks=40):
    """Open the composite calendar and keep going until no more events appear:
    scroll to the bottom (lazy loading) and click any Next / Load more / Show more control."""
    from playwright.sync_api import sync_playwright
    rows, text = [], ""
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_context(user_agent=UA, viewport={"width": 1300, "height": 900}).new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        try:
            page.wait_for_function("() => /\\d{2}\\.\\d{2}\\.\\d{2}/.test(document.body.innerText)", timeout=30000)
        except Exception:
            pass
        text = page.inner_text("body")
        try:
            api_games, sample, raw = fetch_api_games(page.context, BASE_FOR_API[0])
        except Exception as exc:
            api_games, sample, raw = [], [], 0
            print(f"[schedule] calendar API failed: {exc}", file=sys.stderr)
        print(f"[schedule] calendar API: {raw} events, {len(api_games)} usable")
        if sample:
            print("[schedule] SAMPLE API EVENT (paste this if opponents, home/away or venues look wrong):")
            print(json.dumps(sample[0], indent=1, default=str)[:2500])
        if api_games:
            b.close()
            return api_games, text
        rows += collect_rows(page)
        try:  # the month grid shows only sport codes; the list view carries opponent and time
            lv = page.locator("a, button").filter(has_text=re.compile(r"^\s*list( view)?\s*$", re.I))
            if lv.count():
                lv.first.click(timeout=5000)
                page.wait_for_timeout(1500)
                rows += collect_rows(page)
        except Exception:
            pass
        idle = 0
        for _ in range(max_clicks):
            before = len(set(rows))
            try:
                page.mouse.wheel(0, 20000)
            except Exception:
                pass
            ctl = page.locator("a, button").filter(has_text=MORE_RE)
            if not ctl.count():
                ctl = page.locator("[aria-label*='next' i], [aria-label*='more' i], [title*='next' i]")
            if ctl.count():
                try:
                    ctl.first.click(timeout=5000)
                except Exception:
                    pass
            page.wait_for_timeout(1500)
            rows += collect_rows(page)
            if len(set(rows)) == before:
                idle += 1
                if idle >= 2 or not ctl.count():
                    break
            else:
                idle = 0
        # Still short of what a season should hold? Try asking the calendar for later months directly.
        # Several address styles are tried; the first one that yields new events is reused and logged.
        have = set(rows)
        dates = [d for d in (DATE_RE.search(r) for r in have) if d]
        last = max((dt.date(2000 + int(d.group(3)), int(d.group(1)), int(d.group(2))) for d in dates), default=None)
        horizon = dt.date.today() + dt.timedelta(days=75)
        if last is None or last < horizon:
            styles = [
                "{u}?date={m}/1/{y}", "{u}?date={m}%2F1%2F{y}&vtype=list", "{u}?vtype=month&date={m}/1/{y}",
                "{u}?vtype=list&date={m}/1/{y}", "{u}?month={m}&year={y}", "{u}?date={y}-{m:02d}-01",
            ]
            good = None
            cur = (last or dt.date.today()).replace(day=1)
            for _ in range(6):
                cur = (cur + dt.timedelta(days=32)).replace(day=1)
                for style in ([good] if good else styles):
                    link = style.format(u=url, m=cur.month, y=cur.year)
                    try:
                        page.goto(link, wait_until="domcontentloaded", timeout=45000)
                        page.wait_for_timeout(2500)
                        new_rows = [r for r in collect_rows(page) if r not in have]
                    except Exception:
                        new_rows = []
                    if new_rows:
                        if not good:
                            good = style
                            print(f"[schedule] later months load with: {style.replace('{u}', url)}")
                        rows += new_rows
                        have.update(new_rows)
                        break
        if os.environ.get("SCHEDULE_DIAG", "1") == "1" and (last is None or last < horizon):
            try:
                dpage = page.context.new_page()
                seen_json = []
                dpage.on("response", lambda r: seen_json.append(r) if "json" in (r.headers.get("content-type", "")) else None)
                dpage.goto(url, wait_until="domcontentloaded", timeout=45000)
                dpage.wait_for_timeout(6000)
                print("[schedule] DIAGNOSTIC (paste everything from here to the end of this step)", file=sys.stderr)
                print(dpage.evaluate(DIAG_JS)[:7000], file=sys.stderr)
                print("\nJSON RESPONSES THE PAGE LOADED:", file=sys.stderr)
                for r in seen_json[:25]:
                    try:
                        body = r.text()
                    except Exception:
                        body = ""
                    print(f"- {r.status} {r.url[:200]}  ({len(body)} bytes)  {body[:300]!r}", file=sys.stderr)
            except Exception as exc:
                print(f"[schedule] diagnostic failed: {exc}", file=sys.stderr)
        b.close()
    return rows, text


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="site/schedule.json")
    ap.add_argument("--base", default=BASE)
    ap.add_argument("--rows-file", help="test hook: JSON list of row texts instead of opening the browser")
    a = ap.parse_args()
    out = Path(a.out)
    try:
        old = json.loads(out.read_text()) if out.exists() else {}
    except ValueError:
        old = {}
    url = f"{a.base}/calendar"
    BASE_FOR_API[0] = a.base
    try:
        if a.rows_file:
            rows, text = json.loads(Path(a.rows_file).read_text()), ""
        else:
            rows, text = scrape_calendar(url)
        games, seen = [], set()
        for r in rows:
            if isinstance(r, dict):          # already parsed from the calendar API
                games.append(r)
                continue
            g = parse_calendar_row(r)
            k = g and (g["date"], g["sport_key"], g["opponent"], g["time"])
            if g and k not in seen:
                seen.add(k)
                games.append(g)
        if not games:
            print("[schedule] opened the calendar but found no events. First part of the page text:", file=sys.stderr)
            print((text or "\n---\n".join(rows))[:3000], file=sys.stderr)
            raise ValueError("no events could be read from the calendar page")
    except Exception as exc:
        print(f"[schedule] {exc}", file=sys.stderr)
        if old.get("sports"):
            for s in old["sports"]:
                s["status"] = "stale"
            old["status"] = "stale"
            old["error"] = str(exc)[:200]
            out.write_text(json.dumps(old, indent=2, ensure_ascii=False) + "\n")
        return 1

    unknown = sum(1 for g in games if g.get("home_known") is False)
    if unknown:
        print(f"[schedule] WARNING: {unknown} events had no readable home/away field and are treated as away")
    for g in games:
        g.pop("home_known", None)
        g.pop("id", None)
    games.sort(key=lambda g: (g["date"], g["time"] or "", g["sport"]))
    by = {}
    for g in games:
        by.setdefault(g["sport_key"], []).append(g)
    sports = [{"key": k, "name": v[0]["sport"], "gender": v[0]["gender"], "status": "ok", "games": v}
              for k, v in sorted(by.items(), key=lambda kv: kv[1][0]["sport"])]
    home = [g for g in games if g["home"]]
    print(f"[schedule] {len(games)} events from {games[0]['date']} to {games[-1]['date']}, {len(home)} at home")
    for s in sports:
        print(f"[schedule]   {s['name']}: {len(s['games'])} events, {sum(1 for g in s['games'] if g['home'])} home")
    new = {"source": url, "status": "ok", "sports": sports, "home_games": home}
    if json.dumps(new, sort_keys=True) != json.dumps({k: old.get(k) for k in new}, sort_keys=True):
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps({"generated_at": now_iso(), **new}, indent=2, ensure_ascii=False) + "\n")
        print(f"[schedule] wrote {out}")
    else:
        print("[schedule] unchanged")
    return 0


if __name__ == "__main__":
    sys.exit(main())
