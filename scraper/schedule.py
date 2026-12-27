
"""
SCSU ALL-SPORTS HOME SCHEDULE SCRAPER

Fetches events from the St. Cloud State athletics calendar API.

Output:
site/schedule.json

Includes:
- All sports
- All parsed calendar events
- All home games
- One next home game per sport (calculated by the website)
- Full diagnostic event output
"""

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = "https://scsuhuskies.com"
SOURCE = BASE + "/calendar"

DAYS_AHEAD = 400
CHUNK_DAYS = 30

VENUES = {
    "mens-ice-hockey": "Herb Brooks National Hockey Center",
    "womens-ice-hockey": "Herb Brooks National Hockey Center",
    "mens-basketball": "Halenbeck Hall",
    "womens-basketball": "Halenbeck Hall",
    "volleyball": "Halenbeck Hall",
    "wrestling": "Halenbeck Hall",
}

HOME_CITY = "St. Cloud, Minn."

SPORTS = {
    "MHOCKEY": ("mens-ice-hockey", "Men's Hockey", "men"),
    "WHOCKEY": ("womens-ice-hockey", "Women's Hockey", "women"),
    "MBB": ("mens-basketball", "Men's Basketball", "men"),
    "WBB": ("womens-basketball", "Women's Basketball", "women"),
    "WREST": ("wrestling", "Wrestling", "men"),
    "WRES": ("wrestling", "Wrestling", "men"),
    "WRESTLING": ("wrestling", "Wrestling", "men"),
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
}


def now_iso():
    return (
        dt.datetime.now(dt.timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def clean(value):
    return re.sub(r"\s+", " ", str(value or "").replace("\xa0", " ")).strip()


def slug(value):
    return re.sub(
        r"[^a-z0-9]+",
        "-",
        clean(value).lower()
    ).strip("-")


def walk(obj):
    """Walk every nested dictionary and list."""
    if isinstance(obj, dict):
        for key, value in obj.items():
            yield str(key).lower(), value
            yield from walk(value)

    elif isinstance(obj, list):
        for value in obj:
            yield from walk(value)


def find_value(obj, names):
    """Find the first populated value matching a field name."""
    names = {name.lower() for name in names}

    for key, value in walk(obj):
        if key in names and value not in (None, "", [], {}):
            return value

    return None


def text_value(value):
    if isinstance(value, str):
        return clean(value)

    if isinstance(value, dict):
        preferred = (
            "title",
            "name",
            "displayname",
            "fullname",
            "shortname",
            "school",
            "text",
            "label",
        )

        for wanted in preferred:
            for key, item in value.items():
                if str(key).lower() == wanted and isinstance(item, str):
                    if clean(item):
                        return clean(item)

    return ""


def get_sport(event):
    sport = event.get("sport")

    if isinstance(sport, dict):
        name = text_value(sport)
        abbreviation = clean(sport.get("abbreviation", "")).upper()
    else:
        name = clean(sport)
        abbreviation = ""

    if abbreviation in SPORTS:
        key, display, gender = SPORTS[abbreviation]
        return key, display, gender

    normalized = slug(name)

    for key, display, gender in SPORTS.values():
        if name.lower() == display.lower():
            return key, display, gender

    gender = ""
    if "women" in name.lower():
        gender = "women"
    elif "men" in name.lower():
        gender = "men"

    return normalized or "other", name or "Other", gender


def get_home_status(event):
    """
    Determine whether the event is home, away, or unknown.
    Never assume an unknown event is a home game.
    """

    keys = (
        "locationindicator",
        "homeaway",
        "home_away",
        "athome",
        "ishome",
        "home",
        "atvs",
        "vsat",
        "indicator",
    )

    for key, value in walk(event):
        if key not in keys:
            continue

        if isinstance(value, bool):
            return value

        value = clean(value).lower()

        if value in ("h", "home", "vs", "vs.", "true", "1"):
            return True

        if value in ("a", "away", "at", "false", "0"):
            return False

        if value in ("n", "neutral"):
            return False

    opponent = text_value(find_value(event, ("opponent",)) or "")
    opponent = opponent.lower()

    if opponent.startswith("vs"):
        return True

    if opponent.startswith("at "):
        return False

    return None


def get_opponent(event):
    """
    Search multiple possible calendar API fields for the opponent.
    """

    opponent = find_value(
        event,
        (
            "opponent",
            "opponentname",
            "opponentschool",
            "opponenttitle",
            "competitor",
            "competitorname",
            "teamname",
        )
    )

    result = text_value(opponent)

    if not result:
        result = text_value(
            find_value(
                event,
                (
                    "eventname",
                    "name",
                    "title",
                    "description",
                )
            )
        )

    result = re.sub(r"^(vs\.?|at)\s+", "", result, flags=re.I)
    return clean(result)


def get_datetime(event):
    value = event.get("date")

    if not value:
        value = find_value(event, ("startdate", "start", "datetime"))

    if not value:
        return None, None

    value = str(value)

    match = re.search(
        r"(\d{4}-\d{2}-\d{2})(?:[T ](\d{2}):(\d{2}))?",
        value
    )

    if not match:
        return None, None

    date = match.group(1)
    hour = match.group(2)
    minute = match.group(3)

    game_time = None

    if hour and (hour, minute) != ("00", "00"):
        h = int(hour)
        game_time = (
            f"{(h % 12) or 12}:{minute} "
            f"{'PM' if h >= 12 else 'AM'}"
        )

    return date, game_time


def parse_event(event):
    date, game_time = get_datetime(event)

    if not date:
        return None

    sport_key, sport_name, gender = get_sport(event)

    opponent = get_opponent(event)

    if not opponent:
        return None

    home = get_home_status(event)

    location = find_value(
        event,
        ("location", "venue", "facility", "site")
    )

    venue = text_value(location)

    if not venue and home:
        venue = VENUES.get(sport_key, "")

    city = HOME_CITY if home and venue else ""

    conference = find_value(
        event,
        ("isconference", "conference")
    )

    if isinstance(conference, dict):
        conference = conference.get("value", False)

    return {
        "date": date,
        "time": game_time,
        "opponent": opponent,
        "venue": venue,
        "city": city,
        "home": home is True,
        "home_known": home is not None,
        "conference": conference is True,
        "sport": sport_name,
        "sport_key": sport_key,
        "gender": gender,
        "final": str(
            event.get("gameStateDisplay", "")
        ).upper() == "GAMECOMPLETE",
    }


def fetch_events(context, start, end):
    url = (
        f"{BASE}/api/v2/Calendar/previews/from/"
        f"{start.month}-{start.day}-{start.year}/to/"
        f"{end.month}-{end.day}-{end.year}"
    )

    response = context.request.get(
        url,
        headers={"Accept": "application/json"},
        timeout=45000
    )

    if not response.ok:
        print(
            f"[schedule] HTTP {response.status}: {url}",
            file=sys.stderr
        )
        return []

    try:
        data = response.json()
    except Exception:
        print("[schedule] API did not return JSON", file=sys.stderr)
        return []

    if not isinstance(data, list):
        print("[schedule] Unexpected API response structure", file=sys.stderr)
        return []

    events = []

    for day in data:
        if not isinstance(day, dict):
            continue

        day_events = day.get("events", [])

        if isinstance(day_events, list):
            events.extend(day_events)

    return events


def scrape():
    today = dt.datetime.now(
        dt.timezone.utc
    ).date()

    end = today + dt.timedelta(days=DAYS_AHEAD)

    all_events = []
    seen = set()

    with sync_playwright() as p:
        browser = p.chromium.launch()
        context = browser.new_context()

        page = context.new_page()

        print(f"[schedule] Opening {SOURCE}")

        page.goto(
            SOURCE,
            wait_until="domcontentloaded",
            timeout=60000
        )

        page.wait_for_timeout(3000)

        current = today

        while current <= end:
            stop = min(
                current + dt.timedelta(days=CHUNK_DAYS - 1),
                end
            )

            print(
                f"[schedule] Fetching "
                f"{current} to {stop}"
            )

            try:
                events = fetch_events(
                    context,
                    current,
                    stop
                )

                for event in events:
                    event_id = event.get("id")

                    identity = (
                        str(event_id)
                        if event_id is not None
                        else json.dumps(event, sort_keys=True)
                    )

                    if identity not in seen:
                        seen.add(identity)
                        all_events.append(event)

            except Exception as exc:
                print(
                    f"[schedule] Request error: {exc}",
                    file=sys.stderr
                )

            current = stop + dt.timedelta(days=1)

        browser.close()

    return all_events


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--out",
        default="site/schedule.json"
    )

    args = parser.parse_args()

    output = Path(args.out)

    try:
        old = json.loads(
            output.read_text(encoding="utf-8")
        ) if output.exists() else {}
    except Exception:
        old = {}

    try:
        events = scrape()

        print(f"\n[schedule] Found {len(events)} raw events.")

        if events:
            print("\n===== FIRST RAW CALENDAR EVENT =====")
            print(
                json.dumps(
                    events[0],
                    indent=2,
                    ensure_ascii=False
                )
            )
            print("===== END RAW EVENT =====\n")

        games = []
        seen = set()
        unknown_sports = set()

        for event in events:
            game = parse_event(event)

            if not game:
                continue

            identity = (
                game["date"],
                game["sport_key"],
                game["opponent"],
                game["time"],
            )

            if identity in seen:
                continue

            seen.add(identity)
            games.append(game)

        if not games:
            raise ValueError(
                "No games could be parsed. "
                "Check the raw calendar event output."
            )

        games.sort(
            key=lambda g: (
                g["date"],
                g["time"] or "",
                g["sport"]
            )
        )

        by_sport = {}

        for game in games:
            by_sport.setdefault(
                game["sport_key"],
                []
            ).append(game)

        sports = []

        for key, sport_games in sorted(
            by_sport.items(),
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

        for game in games:
            if not game["home_known"]:
                unknown_sports.add(game["sport"])

        print("\n===== SCHEDULE SUMMARY =====")
        print(f"Total events parsed: {len(games)}")
        print(f"Sports found: {len(sports)}")
        print(f"Home games found: {len(home_games)}")

        for sport in sports:
            count = sum(
                1 for game in sport["games"]
                if game["home"]
            )

            print(
                f"{sport['name']}: "
                f"{len(sport['games'])} total, "
                f"{count} home"
            )

        if unknown_sports:
            print(
                "\nWARNING: Home/away status unknown for: "
                + ", ".join(sorted(unknown_sports))
            )

        result = {
            "generated_at": now_iso(),
            "source": SOURCE,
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
                result,
                indent=2,
                ensure_ascii=False
            ) + "\n",
            encoding="utf-8"
        )

        print(f"\n[schedule] Successfully wrote {output}")

    except Exception as exc:
        print(
            f"\n[schedule] ERROR: {exc}",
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
                "[schedule] Preserved previous working schedule."
            )

        sys.exit(1)


if __name__ == "__main__":
    main()
