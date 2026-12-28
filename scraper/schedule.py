
"""
St. Cloud State Athletics - All Sports Schedule Scraper

Uses the Sidearm daily calendar endpoint:
https://scsuhuskies.com/api/v2/Calendar/at/YYYY-MM-DD

Fetches every day across the next 90 days and builds:
- All sports and their games
- All home games
- The next home game for every sport

Writes site/schedule.json
"""

import argparse
import datetime as dt
import json
import re
import sys
import time
from pathlib import Path
from zoneinfo import ZoneInfo

import requests


BASE = "https://scsuhuskies.com"
SOURCE = BASE + "/calendar"
API = BASE + "/api/v2/Calendar/at/{}"

DAYS_AHEAD = 90
REQUEST_DELAY = 0.05
TIMEOUT = 30

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; SCSUStandings/1.0)",
    "Accept": "application/json",
}

VENUES = {
    "mens-ice-hockey": "Herb Brooks National Hockey Center",
    "womens-ice-hockey": "Herb Brooks National Hockey Center",
    "mens-basketball": "Halenbeck Hall",
    "womens-basketball": "Halenbeck Hall",
    "volleyball": "Halenbeck Hall",
    "wrestling": "Halenbeck Hall",
}

def clean(value):
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip()


def slug(value):
    return re.sub(
        r"[^a-z0-9]+",
        "-",
        clean(value).lower()
    ).strip("-")


def current_date():
    return dt.datetime.now(
        ZoneInfo("America/Chicago")
    ).date()


def get_sport(event):
    sport = event.get("sport") or {}

    if isinstance(sport, dict):
        name = clean(
            sport.get("title")
            or sport.get("shortDisplay")
            or sport.get("abbreviation")
        )

        shortname = clean(
            sport.get("shortname")
            or sport.get("globalSportShortname")
        )
    else:
        name = clean(sport)
        shortname = ""

    if not name:
        name = "Other"

    key_map = {
        "mbball": "mens-basketball",
        "wbball": "womens-basketball",
        "mhockey": "mens-ice-hockey",
        "whockey": "womens-ice-hockey",
        "wrest": "wrestling",
        "wrestling": "wrestling",
        "vb": "volleyball",
        "volleyball": "volleyball",
        "softball": "softball",
        "baseball": "baseball",
        "msoc": "mens-soccer",
        "wsoc": "womens-soccer",
        "mswim": "mens-swimming",
        "wswim": "womens-swimming",
        "wten": "womens-tennis",
        "wtf": "womens-track",
        "mxc": "mens-cross-country",
        "wxc": "womens-cross-country",
        "mgolf": "mens-golf",
        "wgolf": "womens-golf",
        "nordic": "nordic-skiing",
    }

    key = key_map.get(shortname.lower())

    if not key:
        key = slug(name)

    if "women" in name.lower():
        gender = "women"
    elif "men" in name.lower():
        gender = "men"
    elif key in ("volleyball", "softball", "womens-tennis",
                 "womens-track", "womens-cross-country",
                 "womens-golf", "womens-swimming",
                 "womens-ice-hockey"):
        gender = "women"
    else:
        gender = "men"

    return key, name, gender


def get_opponent(event):
    opponent = event.get("opponent")

    if isinstance(opponent, dict):
        return clean(
            opponent.get("title")
            or opponent.get("name")
        )

    if isinstance(opponent, str):
        return clean(
            re.sub(r"^(vs\.?|at)\s+", "", opponent, flags=re.I)
        )

    opponents = event.get("opponents")

    if isinstance(opponents, list) and opponents:
        first = opponents[0]
        if isinstance(first, dict):
            return clean(first.get("title") or first.get("name"))
        return clean(first)

    return clean(
        event.get("eventName")
        or event.get("title")
        or event.get("name")
    )


def get_home_status(event):
    indicator = clean(
        event.get("locationIndicator")
    ).upper()

    at_vs = clean(
        event.get("atVs")
    ).lower()

    if indicator in ("H", "HOME"):
        return True

    if indicator in ("A", "AWAY", "N", "NEUTRAL"):
        return False

    if at_vs in ("vs", "vs."):
        return True

    if at_vs == "at":
        return False

    neutral = event.get("neutralHometeam")

    if neutral is not None:
        return False

    return None


def get_time(event):
    value = clean(event.get("time"))

    if not value:
        return None

    if value.lower() in ("tbd", "time tba", "tba"):
        return None

    return value


def parse_event(event, calendar_date):
    if not isinstance(event, dict):
        return None

    raw_date = clean(
        event.get("date")
        or event.get("dateUtc")
    )

    if raw_date:
        try:
            game_date = dt.date.fromisoformat(
                raw_date[:10]
            ).isoformat()
        except ValueError:
            game_date = calendar_date.isoformat()
    else:
        game_date = calendar_date.isoformat()

    key, sport_name, gender = get_sport(event)

    opponent = get_opponent(event)

    if not opponent:
        return None

    home = get_home_status(event)

    # Do not invent home/away information.
    # Unknown games remain in the complete sports schedule,
    # but are excluded from the confirmed home-game list.

    facility = event.get("facility") or {}

    if isinstance(facility, dict):
        venue = clean(facility.get("title"))
    else:
        venue = clean(facility)

    location = clean(event.get("location"))

    if home and not venue:
        venue = VENUES.get(key, "")

    if home and not location:
        location = "St. Cloud, Minn."

    state = clean(
        event.get("gameStateDisplay")
    ).upper()

    return {
        "date": game_date,
        "time": get_time(event),
        "opponent": opponent,
        "venue": venue,
        "city": location,
        "home": home is True,
        "conference": bool(event.get("conference", False)),
        "sport": sport_name,
        "sport_key": key,
        "gender": gender,
        "final": state in (
            "GAMECOMPLETE",
            "FINAL",
            "COMPLETE",
        ),
        "status": state,
        "id": event.get("id"),
    }


def fetch_day(session, date):
    url = API.format(date.isoformat())

    try:
        response = session.get(
            url,
            timeout=TIMEOUT,
        )

        response.raise_for_status()

        data = response.json()

        if isinstance(data, list):
            return data

        if isinstance(data, dict):
            for field in ("events", "data", "results"):
                if isinstance(data.get(field), list):
                    return data[field]

        print(
            f"[schedule] Unexpected response for {date}",
            file=sys.stderr,
        )

        return None

    except Exception as exc:
        print(
            f"[schedule] Request failed for {date}: {exc}",
            file=sys.stderr,
        )
        return None


def fetch_all_games():
    today = current_date()
    end_date = today + dt.timedelta(days=DAYS_AHEAD)

    print("[schedule] St. Cloud State all-sports scraper")
    print(f"[schedule] Starting: {today}")
    print(f"[schedule] Ending:   {end_date}")
    print("[schedule] Using daily calendar API")

    session = requests.Session()
    session.headers.update(HEADERS)

    games = []
    seen = set()
    failed_days = 0
    successful_days = 0

    current = today

    while current <= end_date:
        print(
            f"[schedule] Fetching {current.isoformat()}",
            flush=True,
        )

        events = fetch_day(session, current)

        if events is None:
            failed_days += 1
        else:
            successful_days += 1

            for event in events:
                game = parse_event(event, current)

                if not game:
                    continue

                game_id = game.get("id")

                if game_id is not None:
                    unique_key = str(game_id)
                else:
                    unique_key = (
                        game["date"],
                        game["sport_key"],
                        game["opponent"],
                        game["time"],
                    )

                if unique_key in seen:
                    continue

                seen.add(unique_key)
                games.append(game)

        current += dt.timedelta(days=1)

        if current <= end_date:
            time.sleep(REQUEST_DELAY)

    session.close()

    games.sort(
        key=lambda g: (
            g["date"],
            g["time"] or "",
            g["sport"],
        )
    )

    print()
    print(f"[schedule] Successful days: {successful_days}")
    print(f"[schedule] Failed days: {failed_days}")
    print(f"[schedule] Total games: {len(games)}")

    return games, failed_days, successful_days


def build_schedule(games):
    by_sport = {}

    for game in games:
        by_sport.setdefault(
            game["sport_key"], []
        ).append(game)

    sports = []

    for key, sport_games in sorted(
        by_sport.items(),
        key=lambda item: item[1][0]["sport"],
    ):
        sport_games.sort(
            key=lambda g: (
                g["date"],
                g["time"] or "",
            )
        )

        sports.append({
            "key": key,
            "name": sport_games[0]["sport"],
            "gender": sport_games[0]["gender"],
            "status": "ok",
            "games": sport_games,
        })

    today = current_date().isoformat()

    home_games = [
        game for game in games
        if game["home"]
        and game["date"] >= today
        and not game["final"]
    ]

    home_games.sort(
        key=lambda g: (
            g["date"],
            g["time"] or "",
            g["sport"],
        )
    )

    # Select the next home game independently for every sport.
    next_home_games = []

    for sport in sports:
        upcoming = [
            game for game in sport["games"]
            if game["home"]
            and game["date"] >= today
            and not game["final"]
        ]

        if upcoming:
            next_home_games.append(upcoming[0])

    next_home_games.sort(
        key=lambda g: (
            g["date"],
            g["time"] or "",
            g["sport"],
        )
    )

    return {
        "generated_at": dt.datetime.now(
            dt.timezone.utc
        ).replace(microsecond=0).isoformat().replace(
            "+00:00", "Z"
        ),
        "source": SOURCE,
        "status": "ok",
        "range_days": DAYS_AHEAD,
        "sports": sports,
        "home_games": home_games,
        "next_home_games": next_home_games,
    }


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--out",
        default="site/schedule.json",
    )

    args = parser.parse_args()

    output = Path(args.out)

    old = {}

    if output.exists():
        try:
            old = json.loads(
                output.read_text(encoding="utf-8")
            )
        except Exception:
            old = {}

    try:
        games, failed_days, successful_days = fetch_all_games()

        if not games:
            raise ValueError(
                "No usable games were returned by the daily calendar API."
            )

        if successful_days == 0:
            raise ValueError(
                "All calendar requests failed."
            )

        if failed_days:
            raise ValueError(
                f"{failed_days} calendar days failed. "
                "Keeping the previous schedule to avoid publishing incomplete data."
            )

        schedule = build_schedule(games)

        print()
        print("===== SCHEDULE SUMMARY =====")
        print(
            f"Sports found: {len(schedule['sports'])}"
        )
        print(
            f"All games: {len(games)}"
        )
        print(
            f"Home games: {len(schedule['home_games'])}"
        )
        print(
            f"Next home games: {len(schedule['next_home_games'])}"
        )

        for sport in schedule["sports"]:
            upcoming = next(
                (
                    game for game in schedule["next_home_games"]
                    if game["sport_key"] == sport["key"]
                ),
                None,
            )

            print(
                f"{sport['name']}: "
                f"{len(sport['games'])} total games"
            )

            if upcoming:
                print(
                    f"  Next home game: "
                    f"{upcoming['date']} vs {upcoming['opponent']}"
                )
            else:
                print("  No confirmed upcoming home game in range")

        output.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        output.write_text(
            json.dumps(
                schedule,
                indent=2,
                ensure_ascii=False,
            ) + "\n",
            encoding="utf-8",
        )

        print()
        print(
            f"[schedule] Successfully wrote {output}"
        )

        return 0

    except Exception as exc:
        print(
            f"[schedule] ERROR: {exc}",
            file=sys.stderr,
        )

        if old.get("sports"):
            old["status"] = "stale"

            for sport in old["sports"]:
                sport["status"] = "stale"

            old["error"] = str(exc)[:300]

            output.parent.mkdir(
                parents=True,
                exist_ok=True,
            )

            output.write_text(
                json.dumps(
                    old,
                    indent=2,
                    ensure_ascii=False,
                ) + "\n",
                encoding="utf-8",
            )

            print(
                "[schedule] Preserved previous working schedule."
            )

        return 1


if __name__ == "__main__":
    sys.exit(main())
