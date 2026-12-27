
"""
SCSU Home Schedule Scraper

Reads the official SCSU composite calendar in List View.
Extracts sport, date, time, opponent and home/away status.
Writes site/schedule.json for the GitHub Pages website.
"""

import argparse
import datetime as dt
import json
import re
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = "https://scsuhuskies.com"
SOURCE = BASE + "/calendar"

SPORTS = {
    "MHOCKEY": ("mens-ice-hockey", "Men's Hockey", "men"),
    "WHOCKEY": ("womens-ice-hockey", "Women's Hockey", "women"),
    "MBB": ("mens-basketball", "Men's Basketball", "men"),
    "WBB": ("womens-basketball", "Women's Basketball", "women"),
    "WREST": ("wrestling", "Wrestling", "men"),
    "WRES": ("wrestling", "Wrestling", "men"),
    "VB": ("volleyball", "Volleyball", "women"),
    "WVB": ("volleyball", "Volleyball", "women"),
    "SB": ("softball", "Softball", "women"),
    "SOFT": ("softball", "Softball", "women"),
    "BASE": ("baseball", "Baseball", "men"),
    "BSB": ("baseball", "Baseball", "men"),
    "MSOC": ("mens-soccer", "Men's Soccer", "men"),
    "WSOC": ("womens-soccer", "Women's Soccer", "women"),
    "MSWIM": ("mens-swimming", "Men's Swim & Dive", "men"),
    "WSWIM": ("womens-swimming", "Women's Swim & Dive", "women"),
    "WTEN": ("womens-tennis", "Women's Tennis", "women"),
    "WTF": ("womens-track", "Women's Track & Field", "women"),
    "MXC": ("mens-cross-country", "Men's Cross Country", "men"),
    "WXC": ("womens-cross-country", "Women's Cross Country", "women"),
    "MGOLF": ("mens-golf", "Men's Golf", "men"),
    "WGOLF": ("womens-golf", "Women's Golf", "women"),
    "NORDIC": ("nordic-skiing", "Nordic Skiing", "women"),
}

VENUES = {
    "mens-ice-hockey": "Herb Brooks National Hockey Center",
    "womens-ice-hockey": "Herb Brooks National Hockey Center",
    "mens-basketball": "Halenbeck Hall",
    "womens-basketball": "Halenbeck Hall",
    "volleyball": "Halenbeck Hall",
    "wrestling": "Halenbeck Hall",
}

HOME_CITY = "St. Cloud, Minn."

# Find the smallest visible event container containing:
# a calendar date, a sport code, and vs/at opponent text.
EXTRACT_JS = r"""
() => {
    const dateRE = /\b\d{2}\.\d{2}\.\d{2}\b/;
    const codeRE = /\b(MHOCKEY|WHOCKEY|MBB|WBB|WREST|WRES|VB|WVB|SB|SOFT|BASE|BSB|MSOC|WSOC|MSWIM|WSWIM|WTEN|WTF|MXC|WXC|MGOLF|WGOLF|NORDIC)\b/;
    const sideRE = /\b(vs\.?|at)\s+/i;

    const candidates = [];

    for (const el of document.querySelectorAll("body *")) {
        if (!el.children.length) continue;

        const text = (el.innerText || "")
            .replace(/\s+/g, " ")
            .trim();

        if (!dateRE.test(text)) continue;
        if (!codeRE.test(text)) continue;
        if (!sideRE.test(text)) continue;

        // Avoid collecting an entire calendar or page.
        if (text.length > 1200) continue;

        candidates.push({el, text});
    }

    // Keep the smallest matching event container.
    candidates.sort((a, b) => a.text.length - b.text.length);

    const output = [];
    const seen = new Set();

    for (const item of candidates) {
        const text = item.text;

        if (seen.has(text)) continue;

        // Ignore a candidate if a smaller matching candidate
        // already represents the same event.
        seen.add(text);
        output.push(text);
    }

    return output;
}
"""


def clean(value):
    return re.sub(r"\s+", " ", str(value or "")).strip()


def month_starts(days):
    today = dt.date.today()
    current = today.replace(day=1)

    for _ in range(days // 28 + 2):
        yield current

        if current.month == 12:
            current = dt.date(current.year + 1, 1, 1)
        else:
            current = dt.date(current.year, current.month + 1, 1)


def parse_row(text):
    text = clean(text)

    # Find the sport code.
    code_match = re.search(
        r"\b(" + "|".join(map(re.escape, SPORTS)) + r")\b",
        text,
        re.I
    )

    if not code_match:
        return None

    code = code_match.group(1).upper()

    if code not in SPORTS:
        return None

    sport_key, sport_name, gender = SPORTS[code]

    # Calendar date: 12.30.26
    date_match = re.search(
        r"\b(\d{2})\.(\d{2})\.(\d{2})\b",
        text
    )

    if not date_match:
        return None

    month, day, year = map(int, date_match.groups())

    try:
        date = dt.date(2000 + year, month, day).isoformat()
    except ValueError:
        return None

    # Time: 6:00 P.M. CT or 7:07 A.M. CT
    time_match = re.search(
        r"\b(\d{1,2}):(\d{2})\s*([AP])\.?\s*M\.?",
        text,
        re.I
    )

    game_time = None

    if time_match:
        hour, minute, period = time_match.groups()
        game_time = (
            f"{int(hour)}:{minute} {period.upper()}M"
        )

    # The official list view explicitly identifies vs and at.
    opponent_match = re.search(
        r"\b(vs\.?|at)\s+(.+?)(?="
        r"\s+(?:Toggle Media Overlay|Stats|Listen|Watch|"
        r"Box Score|Recap|Highlights)\b|$)",
        text,
        re.I
    )

    if not opponent_match:
        return None

    indicator = opponent_match.group(1).lower()
    opponent = clean(opponent_match.group(2))

    opponent = re.sub(
        r"^Image:\s*",
        "",
        opponent,
        flags=re.I
    )

    opponent = re.sub(
        r"\s+\d+$",
        "",
        opponent
    ).strip()

    if not opponent:
        return None

    home = indicator.startswith("vs")

    venue = VENUES.get(sport_key, "") if home else ""
    city = HOME_CITY if home and venue else ""

    return {
        "date": date,
        "time": game_time,
        "opponent": opponent,
        "venue": venue,
        "city": city,
        "home": home,
        "conference": False,
        "sport": sport_name,
        "sport_key": sport_key,
        "gender": gender,
        "final": False,
    }


def scrape_calendar(base, months=13):
    games = []
    seen = set()

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)

        context = browser.new_context(
            viewport={"width": 1400, "height": 1000},
            user_agent=(
                "Mozilla/5.0 (X11; Linux x86_64) "
                "AppleWebKit/537.36 Chrome/120 Safari/537.36"
            )
        )

        page = context.new_page()

        for month in list(month_starts(months * 31))[:months]:
            date_string = f"{month.month}/1/{month.year}"

            url = (
                f"{base}/calendar"
                f"?date={date_string.replace('/', '%2F')}"
                f"&vtype=list"
            )

            print(f"[schedule] Loading {month.strftime('%B %Y')}")

            try:
                page.goto(
                    url,
                    wait_until="domcontentloaded",
                    timeout=60000
                )

                page.wait_for_timeout(2500)

                # Scroll to allow lazy-loaded event cards to appear.
                for _ in range(3):
                    page.evaluate(
                        "window.scrollTo(0, document.body.scrollHeight)"
                    )
                    page.wait_for_timeout(500)

                rows = page.evaluate(EXTRACT_JS)

                print(
                    f"[schedule] Found {len(rows)} event containers"
                )

                if not rows:
                    print(
                        "[schedule] No matching event containers. "
                        "Page text sample:"
                    )
                    print(page.locator("body").inner_text()[:1500])

                for row in rows:
                    game = parse_row(row)

                    if not game:
                        continue

                    key = (
                        game["date"],
                        game["sport_key"],
                        game["opponent"],
                        game["home"],
                        game["time"]
                    )

                    if key not in seen:
                        seen.add(key)
                        games.append(game)

            except Exception as exc:
                print(
                    f"[schedule] Month failed: {exc}",
                    file=sys.stderr
                )

        browser.close()

    games.sort(
        key=lambda g: (
            g["date"],
            g["time"] or "",
            g["sport"]
        )
    )

    return games


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--out",
        default="site/schedule.json"
    )

    parser.add_argument(
        "--base",
        default=BASE
    )

    parser.add_argument(
        "--months",
        type=int,
        default=13
    )

    args = parser.parse_args()

    base = args.base.rstrip("/")
    source = base + "/calendar"

    output = Path(args.out)

    try:
        old = (
            json.loads(output.read_text(encoding="utf-8"))
            if output.exists()
            else {}
        )
    except Exception:
        old = {}

    try:
        games = scrape_calendar(base, args.months)

        print(
            f"[schedule] Parsed {len(games)} games total."
        )

        if not games:
            raise ValueError(
                "No games were parsed. Check the event-container "
                "diagnostics above."
            )

        # Group all games by sport.
        grouped = {}

        for game in games:
            grouped.setdefault(
                game["sport_key"], []
            ).append(game)

        sports = []

        for key, sport_games in sorted(
            grouped.items(),
            key=lambda item: item[1][0]["sport"]
        ):
            sports.append({
                "key": key,
                "name": sport_games[0]["sport"],
                "gender": sport_games[0]["gender"],
                "status": "ok",
                "games": sport_games,
            })

        home_games = [
            game for game in games
            if game["home"]
        ]

        data = {
            "generated_at": (
                dt.datetime.now(dt.timezone.utc)
                .replace(microsecond=0)
                .isoformat()
                .replace("+00:00", "Z")
            ),
            "source": source,
            "status": "ok",
            "sports": sports,
            "home_games": home_games,
        }

        output.parent.mkdir(
            parents=True,
            exist_ok=True
        )

        output.write_text(
            json.dumps(
                data,
                indent=2,
                ensure_ascii=False
            ) + "\n",
            encoding="utf-8"
        )

        print("--------------------------------")
        print(f"[schedule] Total games: {len(games)}")
        print(f"[schedule] Home games: {len(home_games)}")
        print(f"[schedule] Sports found: {len(sports)}")

        for sport in sports:
            count = sum(
                1 for game in sport["games"]
                if game["home"]
            )

            print(
                f"[schedule] {sport['name']}: "
                f"{count} home games"
            )

        print(f"[schedule] Saved {output}")

        return 0

    except Exception as exc:
        print(
            f"[schedule] ERROR: {exc}",
            file=sys.stderr
        )

        if old.get("sports"):
            old["status"] = "stale"
            old["error"] = str(exc)[:300]

            for sport in old["sports"]:
                sport["status"] = "stale"

            output.parent.mkdir(
                parents=True,
                exist_ok=True
            )

            output.write_text(
                json.dumps(
                    old,
                    indent=2,
                    ensure_ascii=False
                ) + "\n",
                encoding="utf-8"
            )

            print(
                "[schedule] Previous schedule preserved."
            )

        return 1


if __name__ == "__main__":
    sys.exit(main())
