
import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

import requests

BASE = "https://scsuhuskies.com"
SOURCE = BASE + "/calendar"
UA = "Mozilla/5.0 (compatible; SCSUHomeSchedule/1.0)"

SPORTS = {
    "MBB": ("mens-basketball", "Men's Basketball", "men"),
    "WBB": ("womens-basketball", "Women's Basketball", "women"),
    "MHOCKEY": ("mens-ice-hockey", "Men's Hockey", "men"),
    "WHOCKEY": ("womens-ice-hockey", "Women's Hockey", "women"),
    "WREST": ("wrestling", "Wrestling", "men"),
    "WRES": ("wrestling", "Wrestling", "men"),
    "VB": ("volleyball", "Volleyball", "women"),
    "WVB": ("volleyball", "Volleyball", "women"),
    "SB": ("softball", "Softball", "women"),
    "BASE": ("baseball", "Baseball", "men"),
    "BSB": ("baseball", "Baseball", "men"),
    "MSWIM": ("mens-swimming", "Men's Swim & Dive", "men"),
    "WSWIM": ("womens-swimming", "Women's Swim & Dive", "women"),
    "WTF": ("womens-track", "Women's Track & Field", "women"),
}

VENUES = {
    "mens-basketball": "Halenbeck Hall",
    "womens-basketball": "Halenbeck Hall",
    "mens-ice-hockey": "Herb Brooks National Hockey Center",
    "womens-ice-hockey": "Herb Brooks National Hockey Center",
    "volleyball": "Halenbeck Hall",
    "wrestling": "Halenbeck Hall",
}

CITY = "St. Cloud, Minn."


def clean(value):
    return re.sub(r"\s+", " ", str(value or "").replace("\xa0", " ")).strip()


def now_iso():
    return (
        dt.datetime.now(dt.timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def find_value(obj, names):
    """Search nested dictionaries and lists for a matching field."""
    if isinstance(obj, dict):
        for key, value in obj.items():
            if key.lower() in names and value not in (None, "", [], {}):
                return value

        for value in obj.values():
            result = find_value(value, names)
            if result not in (None, "", [], {}):
                return result

    elif isinstance(obj, list):
        for value in obj:
            result = find_value(value, names)
            if result not in (None, "", [], {}):
                return result

    return None


def text_value(value):
    if isinstance(value, dict):
        for key in (
            "title", "name", "displayname",
            "fullname", "shortname", "school"
        ):
            for k, v in value.items():
                if k.lower() == key and isinstance(v, str):
                    return clean(v)
        return ""

    return clean(value)


def get_sport(event):
    sport = event.get("sport") or {}

    if isinstance(sport, dict):
        name = clean(sport.get("title"))
        abbreviation = clean(sport.get("abbreviation")).upper()
    else:
        name = clean(sport)
        abbreviation = ""

    if abbreviation in SPORTS:
        return SPORTS[abbreviation]

    for key, value in SPORTS.items():
        if name.lower() == value[1].lower():
            return value

    key = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")

    if not name:
        name = "Other"

    return key or "other", name, ""


def get_home_status(event):
    """
    Return True for home, False for away, None if unknown.
    Check event-level fields before opponent labels.
    """

    fields = (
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

    for field in fields:
        value = event.get(field)

        if value is None:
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

    opponent = text_value(event.get("opponent"))

    if opponent.lower().startswith("vs"):
        return True

    if opponent.lower().startswith("at "):
        return False

    return None


def parse_event(event):
    date_text = clean(event.get("date"))

    match = re.match(
        r"(\d{4}-\d{2}-\d{2})(?:[T ](\d{2}):(\d{2}))?",
        date_text
    )

    if not match:
        return None

    date = match.group(1)

    time = None

    if match.group(2):
        hour = int(match.group(2))
        minute = match.group(3)

        if hour != 0 or minute != "00":
            time = (
                f"{(hour % 12) or 12}:{minute} "
                f"{'PM' if hour >= 12 else 'AM'}"
            )

    sport_key, sport_name, gender = get_sport(event)

    opponent_value = event.get("opponent")
    opponent = text_value(opponent_value)

    if not opponent:
        opponent = clean(
            event.get("name")
            or event.get("title")
            or find_value(event, {"opponentname", "eventname"})
        )

    home = get_home_status(event)

    opponent = re.sub(
        r"^(vs\.?|at)\s+",
        "",
        opponent,
        flags=re.I
    ).strip()

    if not opponent:
        return None

    location = find_value(
        event,
        {"location", "venue", "facility", "site"}
    )

    venue = text_value(location)

    if home and not venue:
        venue = VENUES.get(sport_key, "")

    city = CITY if home and venue else ""

    return {
        "date": date,
        "time": time,
        "opponent": opponent,
        "venue": venue if home else "",
        "city": city if home else "",
        "home": home is True,
        "home_known": home is not None,
        "conference": bool(event.get("isconference", False)),
        "sport": sport_name,
        "sport_key": sport_key,
        "gender": gender,
        "final": str(
            event.get("gameStateDisplay", "")
        ).upper() == "GAMECOMPLETE",
    }


def fetch_events(session, base):
    today = dt.date.today()

    start = today - dt.timedelta(days=7)
    end = today + dt.timedelta(days=400)

    all_events = []
    seen = set()

    while start <= end:
        stop = min(start + dt.timedelta(days=29), end)

        print(
            f"[schedule] Fetching {start} to {stop}"
        )

        url = (
            f"{base}/api/v2/Calendar/previews/from/"
            f"{start.month}-{start.day}-{start.year}/to/"
            f"{stop.month}-{stop.day}-{stop.year}"
        )

        response = session.get(
            url,
            headers={"Accept": "application/json"},
            timeout=60
        )

        response.raise_for_status()

        days = response.json()

        if not isinstance(days, list):
            raise ValueError("Calendar API did not return a list")

        for day in days:
            if not isinstance(day, dict):
                continue

            for event in day.get("events", []):
                if not isinstance(event, dict):
                    continue

                event_id = event.get("id")

                if event_id is None:
                    event_id = json.dumps(
                        event, sort_keys=True, default=str
                    )

                if event_id in seen:
                    continue

                seen.add(event_id)
                all_events.append(event)

        start = stop + dt.timedelta(days=1)

    return all_events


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

    base = args.base.rstrip("/")
    output = Path(args.out)

    old = {}

    if output.exists():
        try:
            old = json.loads(output.read_text())
        except Exception:
            pass

    session = requests.Session()
    session.headers.update({"User-Agent": UA})

    try:
        print(f"[schedule] Opening {base}/calendar")

        events = fetch_events(session, base)

        print(f"\n[schedule] Found {len(events)} raw events.")

        # DIAGNOSTIC: print the first three complete API events.
        for index, event in enumerate(events[:3], start=1):
            print(f"\n===== COMPLETE RAW EVENT {index} =====")
            print(json.dumps(event, indent=2, ensure_ascii=False))
            print(f"===== END RAW EVENT {index} =====")

        games = []

        for event in events:
            game = parse_event(event)

            if game:
                games.append(game)

        if not games:
            raise ValueError(
                "No usable games were returned by the parser"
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
                game["sport_key"], []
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
                "games": sport_games
            })

        home_games = [
            game for game in games
            if game["home"]
        ]

        new_data = {
            "generated_at": now_iso(),
            "source": base + "/calendar",
            "status": "ok",
            "sports": sports,
            "home_games": home_games
        }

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

        unknown = [
            sport["name"]
            for sport in sports
            if any(
                not game["home_known"]
                for game in sport["games"]
            )
        ]

        if unknown:
            print(
                "\nWARNING: Home/away status unknown for: "
                + ", ".join(unknown)
            )

        output.parent.mkdir(
            parents=True,
            exist_ok=True
        )

        output.write_text(
            json.dumps(
                new_data,
                indent=2,
                ensure_ascii=False
            ) + "\n"
        )

        print(f"\n[schedule] Successfully wrote {output}")

        return 0

    except Exception as error:
        print(
            f"\n[schedule] ERROR: {error}",
            file=sys.stderr
        )

        if old.get("sports"):
            old["status"] = "stale"
            old["error"] = str(error)

            output.parent.mkdir(
                parents=True,
                exist_ok=True
            )

            output.write_text(
                json.dumps(old, indent=2) + "\n"
            )

            print(
                "[schedule] Preserved previous working schedule."
            )

        return 1


if __name__ == "__main__":
    sys.exit(main())
