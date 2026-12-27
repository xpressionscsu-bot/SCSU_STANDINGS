
"""SCSU Huskies complete home-game schedule scraper.

Fetches the SCSU athletics calendar and creates site/schedule.json.
Includes every sport in the sport catalog, even when no upcoming
home games are currently scheduled.
"""

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

BASE = "https://scsuhuskies.com"

HOME_CITY = "St. Cloud, Minn."

# Complete sport catalog. Sports without games still appear on the website.
CODES = {
    "MHOCKEY": ("mens-ice-hockey", "Men's Hockey", "men"),
    "WHOCKEY": ("womens-ice-hockey", "Women's Hockey", "women"),
    "MBB": ("mens-basketball", "Men's Basketball", "men"),
    "WBB": ("womens-basketball", "Women's Basketball", "women"),
    "WREST": ("wrestling", "Wrestling", "men"),
    "WRES": ("wrestling", "Wrestling", "men"),
    "WRESTLING": ("wrestling", "Wrestling", "men"),
    "VB": ("volleyball", "Volleyball", "women"),
    "WVB": ("volleyball", "Volleyball", "women"),
    "VOLLEYBALL": ("volleyball", "Volleyball", "women"),
    "SB": ("softball", "Softball", "women"),
    "SOFT": ("softball", "Softball", "women"),
    "SOFTBALL": ("softball", "Softball", "women"),
    "BASE": ("baseball", "Baseball", "men"),
    "BSB": ("baseball", "Baseball", "men"),
    "BASEBALL": ("baseball", "Baseball", "men"),
    "MSOC": ("mens-soccer", "Men's Soccer", "men"),
    "WSOC": ("womens-soccer", "Women's Soccer", "women"),
    "MSWIM": ("mens-swimming", "Men's Swim & Dive", "men"),
    "WSWIM": ("womens-swimming", "Women's Swim & Dive", "women"),
    "MSD": ("mens-swimming", "Men's Swim & Dive", "men"),
    "WSD": ("womens-swimming", "Women's Swim & Dive", "women"),
    "WTEN": ("womens-tennis", "Women's Tennis", "women"),
    "WTENNIS": ("womens-tennis", "Women's Tennis", "women"),
    "WTF": ("womens-track", "Women's Track & Field", "women"),
    "WTRACK": ("womens-track", "Women's Track & Field", "women"),
    "MXC": ("mens-cross-country", "Men's Cross Country", "men"),
    "WXC": ("womens-cross-country", "Women's Cross Country", "women"),
    "MGOLF": ("mens-golf", "Men's Golf", "men"),
    "WGOLF": ("womens-golf", "Women's Golf", "women"),
    "NORDIC": ("nordic-skiing", "Nordic Skiing", "women"),
    "WNORDIC": ("nordic-skiing", "Nordic Skiing", "women"),
}

VENUES = {
    "mens-ice-hockey": "Herb Brooks National Hockey Center",
    "womens-ice-hockey": "Herb Brooks National Hockey Center",
    "mens-basketball": "Halenbeck Hall",
    "womens-basketball": "Halenbeck Hall",
    "volleyball": "Halenbeck Hall",
    "wrestling": "Halenbeck Hall",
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
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")


def walk(obj):
    """Walk every key in a nested API response."""
    stack = [obj]

    while stack:
        current = stack.pop(0)

        if isinstance(current, dict):
            for key, value in current.items():
                yield str(key).lower(), value

                if isinstance(value, (dict, list)):
                    stack.append(value)

        elif isinstance(current, list):
            stack.extend(
                item for item in current
                if isinstance(item, (dict, list))
            )


def find_value(obj, *names):
    for key, value in walk(obj):
        if key in names and value not in (None, "", [], {}):
            return value

    return None


def text_value(value):
    if isinstance(value, dict):
        for key in (
            "title", "name", "displayname",
            "fullname", "shortname", "school"
        ):
            for k, v in value.items():
                if str(k).lower() == key and isinstance(v, str):
                    return clean(v)

        return ""

    return clean(value) if isinstance(value, str) else ""


def home_flag(event):
    """Determine whether an event is home or away."""

    keys = (
        "locationindicator", "homeaway", "home_away",
        "athome", "ishome", "home", "atvs",
        "vsat", "indicator"
    )

    for key in keys:
        value = find_value(event, key)

        if value is None:
            continue

        if isinstance(value, bool):
            return value

        value = str(value).strip().lower()

        if value in ("h", "home", "vs", "vs.", "true", "1"):
            return True

        if value in ("a", "away", "at", "false", "0", "n", "neutral"):
            return False

    opponent = find_value(event, "opponent")
    label = text_value(opponent).lower()

    if label.startswith("vs"):
        return True

    if label.startswith("at "):
        return False

    return None


def parse_event(event):
    """Convert one calendar API event into a schedule game."""

    when = str(
        event.get("date")
        or find_value(event, "startdate", "start")
        or ""
    )

    match = re.match(
        r"(\d{4}-\d{2}-\d{2})(?:[T ](\d{2}):(\d{2}))?",
        when
    )

    if not match:
        return None

    date = match.group(1)
    game_time = None

    if match.group(2) and (match.group(2), match.group(3)) != ("00", "00"):
        hour = int(match.group(2))
        minute = match.group(3)
        game_time = (
            f"{(hour % 12) or 12}:{minute} "
            f"{'PM' if hour >= 12 else 'AM'}"
        )

    sport_value = event.get("sport")
    sport_name = text_value(sport_value) or clean(sport_value) or "Other"

    opponent_value = find_value(event, "opponent")
    opponent = text_value(opponent_value)

    if not opponent and isinstance(opponent_value, str):
        opponent = clean(opponent_value)

    opponent = re.sub(
        r"^(vs\.?|at)\s+",
        "",
        opponent,
        flags=re.I
    ).strip()

    if not opponent:
        opponent = clean(
            event.get("name")
            or event.get("title")
            or find_value(event, "eventname")
            or ""
        )

    if not opponent:
        return None

    home = home_flag(event)

    # Match the calendar's sport name to our catalog.
    sport_match = next(
        (
            item for item in dict.fromkeys(CODES.values())
            if item[1].lower() == sport_name.lower()
        ),
        None
    )

    key = sport_match[0] if sport_match else slug(sport_name)

    gender = (
        sport_match[2] if sport_match
        else "women" if "women" in sport_name.lower()
        else "men" if "men" in sport_name.lower()
        else ""
    )

    location = find_value(
        event, "location", "venue", "facility", "site"
    )

    venue = text_value(location)

    if not venue and isinstance(location, str):
        venue = clean(location)

    if home and not venue:
        venue = VENUES.get(key, "")

    city = HOME_CITY if home and venue else ""

    conference_value = find_value(
        event, "isconference", "conference"
    )

    conference = (
        conference_value is True
        or str(conference_value).lower() == "true"
    )

    state = str(event.get("gameStateDisplay") or "")

    return {
        "date": date,
        "time": game_time,
        "opponent": opponent,
        "venue": venue if home else "",
        "city": city if home else "",
        "home": bool(home),
        "conference": conference,
        "sport": sport_name,
        "sport_key": key,
        "gender": gender,
        "final": state.upper() == "GAMECOMPLETE"
    }


def fetch_games(context, days=365):
    """Fetch calendar events using the SCSU calendar API."""

    today = dt.date.today()
    end = today + dt.timedelta(days=days)

    start = today - dt.timedelta(days=3)

    games = []
    seen = set()
    raw_count = 0

    while start <= end:
        stop = min(start + dt.timedelta(days=29), end)

        url = (
            f"{BASE}/api/v2/Calendar/previews/from/"
            f"{start.month}-{start.day}-{start.year}/to/"
            f"{stop.month}-{stop.day}-{stop.year}"
        )

        print(f"[schedule] Fetching {start} to {stop}")

        response = context.request.get(
            url,
            headers={"Accept": "application/json"},
            timeout=30000
        )

        if not response.ok:
            raise RuntimeError(
                f"Calendar API returned HTTP {response.status}"
            )

        data = response.json()

        if not isinstance(data, list):
            raise RuntimeError("Unexpected calendar API response")

        for day in data:
            for event in (day or {}).get("events") or []:
                raw_count += 1

                game = parse_event(event)

                if not game:
                    continue

                identity = (
                    game["date"],
                    game["sport_key"],
                    game["opponent"],
                    game["time"]
                )

                if identity not in seen:
                    seen.add(identity)
                    games.append(game)

        start = stop + dt.timedelta(days=1)

    print(
        f"[schedule] Found {raw_count} calendar events; "
        f"{len(games)} usable games."
    )

    return games


def build_sports(games):
    """Build every sport, including sports with zero games."""

    catalog = {}

    # Add all sports before adding games.
    # This is the important change that makes every team appear.
    for key, name, gender in dict.fromkeys(CODES.values()):
        if key not in catalog:
            catalog[key] = {
                "key": key,
                "name": name,
                "gender": gender,
                "status": "ok",
                "games": []
            }

    # Add discovered games to the matching sport.
    for game in games:
        key = game["sport_key"]

        if key not in catalog:
            catalog[key] = {
                "key": key,
                "name": game["sport"],
                "gender": game.get("gender", ""),
                "status": "ok",
                "games": []
            }

        catalog[key]["games"].append(game)

    # Sort games within each sport.
    for sport in catalog.values():
        sport["games"].sort(
            key=lambda g: (
                g["date"],
                g.get("time") or ""
            )
        )

    # Sort the sport cards alphabetically.
    return sorted(
        catalog.values(),
        key=lambda sport: sport["name"].lower()
    )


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

    args = parser.parse_args()

    global BASE
    BASE = args.base.rstrip("/")

    output = Path(args.out)

    try:
        old = (
            json.loads(output.read_text(encoding="utf-8"))
            if output.exists()
            else {}
        )
    except (ValueError, OSError):
        old = {}

    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()

            context = browser.new_context(
                user_agent=(
                    "Mozilla/5.0 "
                    "(compatible; HockeyBoard/1.0; personal project)"
                )
            )

            # Load the calendar first to establish the site session.
            page = context.new_page()

            page.goto(
                f"{BASE}/calendar",
                wait_until="domcontentloaded",
                timeout=60000
            )

            games = fetch_games(context)

            browser.close()

        if not games:
            raise RuntimeError("No games were returned by the calendar")

        games.sort(
            key=lambda game: (
                game["date"],
                game.get("time") or "",
                game["sport"]
            )
        )

        sports = build_sports(games)

        home_games = sorted(
            [game for game in games if game["home"]],
            key=lambda game: (
                game["date"],
                game.get("time") or "",
                game["sport"]
            )
        )

        result = {
            "generated_at": now_iso(),
            "source": f"{BASE}/calendar",
            "status": "ok",
            "sports": sports,
            "home_games": home_games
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

        print(
            f"[schedule] Successfully saved {len(home_games)} home games."
        )

        print(
            f"[schedule] Displaying {len(sports)} sports."
        )

        for sport in sports:
            home_count = sum(
                1 for game in sport["games"]
                if game["home"]
            )

            print(
                f"[schedule] {sport['name']}: "
                f"{home_count} home games"
            )

        return 0

    except Exception as error:
        print(
            f"[schedule] ERROR: {error}",
            file=sys.stderr
        )

        # Preserve the previous schedule if scraping fails.
        if old.get("sports"):
            old["status"] = "stale"
            old["error"] = str(error)[:200]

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

        return 1


if __name__ == "__main__":
    sys.exit(main())
