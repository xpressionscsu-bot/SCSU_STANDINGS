
import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

import requests

BASE = "https://scsuhuskies.com"
SOURCE = BASE + "/calendar"

UA = "Mozilla/5.0 (compatible; SCSUHomeSchedule/2.0)"

VENUES = {
    "mens-ice-hockey": "Herb Brooks National Hockey Center",
    "womens-ice-hockey": "Herb Brooks National Hockey Center",
    "mens-basketball": "Halenbeck Hall",
    "womens-basketball": "Halenbeck Hall",
    "volleyball": "Halenbeck Hall",
    "wrestling": "Halenbeck Hall",
}

ALIASES = {
    "men's hockey": ("mens-ice-hockey", "Men's Hockey", "men"),
    "women's hockey": ("womens-ice-hockey", "Women's Hockey", "women"),
    "men's basketball": ("mens-basketball", "Men's Basketball", "men"),
    "women's basketball": ("womens-basketball", "Women's Basketball", "women"),
    "wrestling": ("wrestling", "Wrestling", "men"),
    "volleyball": ("volleyball", "Volleyball", "women"),
    "softball": ("softball", "Softball", "women"),
    "baseball": ("baseball", "Baseball", "men"),
    "men's soccer": ("mens-soccer", "Men's Soccer", "men"),
    "women's soccer": ("womens-soccer", "Women's Soccer", "women"),
    "men's swimming": ("mens-swimming", "Men's Swim & Dive", "men"),
    "women's swimming": ("womens-swimming", "Women's Swim & Dive", "women"),
    "women's tennis": ("womens-tennis", "Women's Tennis", "women"),
    "men's golf": ("mens-golf", "Men's Golf", "men"),
    "women's golf": ("womens-golf", "Women's Golf", "women"),
}


def now_iso():
    return dt.datetime.now(dt.timezone.utc).replace(
        microsecond=0
    ).isoformat().replace("+00:00", "Z")


def clean(value):
    return re.sub(r"\s+", " ", str(value or "").replace("\xa0", " ")).strip()


def slug(value):
    return re.sub(r"[^a-z0-9]+", "-", clean(value).lower()).strip("-")


def text_value(value):
    if isinstance(value, dict):
        for key in (
            "title", "name", "displayName", "fullName",
            "shortName", "school", "value"
        ):
            for actual, val in value.items():
                if actual.lower() == key.lower() and isinstance(val, str):
                    if val.strip():
                        return clean(val)
        return ""

    if isinstance(value, str):
        return clean(value)

    return ""


def find_value(obj, names):
    if not isinstance(obj, dict):
        return None

    names = {n.lower() for n in names}

    for key, value in obj.items():
        if key.lower() in names and value not in (None, "", [], {}):
            return value

    for value in obj.values():
        if isinstance(value, dict):
            result = find_value(value, names)
            if result is not None:
                return result

        elif isinstance(value, list):
            for item in value:
                if isinstance(item, dict):
                    result = find_value(item, names)
                    if result is not None:
                        return result

    return None


def sport_info(value):
    name = text_value(value) or clean(value) or "Other"
    normalized = name.lower()

    if normalized in ALIASES:
        return ALIASES[normalized]

    key = slug(name)

    gender = ""
    if "women" in normalized:
        gender = "women"
    elif "men" in normalized:
        gender = "men"

    return key, name, gender


def parse_date(value):
    if not value:
        return None, None

    value = clean(value)

    match = re.search(
        r"(\d{4}-\d{2}-\d{2})(?:[T ](\d{2}):(\d{2}))?",
        value
    )

    if match:
        date = match.group(1)
        time = None

        if match.group(2):
            hour = int(match.group(2))
            minute = match.group(3)

            if hour or int(minute):
                time = (
                    f"{hour % 12 or 12}:{minute} "
                    f"{'PM' if hour >= 12 else 'AM'}"
                )

        return date, time

    formats = [
        "%m/%d/%Y",
        "%Y/%m/%d",
        "%b %d, %Y",
        "%B %d, %Y",
    ]

    for fmt in formats:
        try:
            parsed = dt.datetime.strptime(value, fmt)
            return parsed.date().isoformat(), None
        except ValueError:
            pass

    return None, None


def home_flag(event):
    keys = [
        "locationIndicator",
        "homeAway",
        "home_away",
        "atHome",
        "isHome",
        "home",
        "atVs",
        "vsAt",
        "indicator",
    ]

    value = find_value(event, keys)

    if isinstance(value, bool):
        return value

    if value is not None:
        value = clean(value).lower()

        if value in ("h", "home", "vs", "vs.", "true", "1"):
            return True

        if value in ("a", "away", "at", "false", "0"):
            return False

        if value in ("n", "neutral"):
            return False

    opponent = find_value(event, ["opponent"])

    opponent = text_value(opponent).lower()

    if opponent.startswith(("vs ", "vs.", "vs")):
        return True

    if opponent.startswith("at "):
        return False

    return None


def parse_event(event):
    if not isinstance(event, dict):
        return None

    date_value = find_value(
        event,
        ["date", "startDate", "start", "eventDate"]
    )

    date, time = parse_date(date_value)

    if not date:
        return None

    sport_value = find_value(
        event,
        ["sport", "sportName", "sportTitle"]
    )

    sport_key, sport_name, gender = sport_info(sport_value)

    opponent_value = find_value(
        event,
        ["opponent", "opponentName", "opponentSchool"]
    )

    opponent = text_value(opponent_value)

    if not opponent:
        opponent = text_value(
            find_value(event, ["eventName", "title", "name"])
        )

    opponent = re.sub(
        r"^(vs\.?|at)\s+",
        "",
        opponent,
        flags=re.I
    ).strip()

    if not opponent:
        return None

    home = home_flag(event)

    if home is None:
        return None

    location = find_value(
        event,
        ["location", "venue", "facility", "site"]
    )

    venue = text_value(location)

    if home and not venue:
        venue = VENUES.get(sport_key, "")

    city = "St. Cloud, Minn." if home else ""

    conference_value = find_value(
        event,
        ["isConference", "conferenceGame"]
    )

    conference = (
        conference_value is True
        or str(conference_value).lower() == "true"
    )

    final_value = find_value(
        event,
        ["gameStateDisplay", "status", "gameStatus"]
    )

    final = "complete" in clean(final_value).lower() or (
        clean(final_value).lower() == "final"
    )

    return {
        "date": date,
        "time": time,
        "opponent": opponent,
        "venue": venue if home else "",
        "city": city,
        "home": home,
        "conference": conference,
        "sport": sport_name,
        "sport_key": sport_key,
        "gender": gender,
        "final": final,
    }


def fetch_games(days=370):
    today = dt.date.today()
    end = today + dt.timedelta(days=days)

    all_events = []
    seen = set()

    with requests.Session() as session:
        session.headers.update({
            "User-Agent": UA,
            "Accept": "application/json",
            "Referer": SOURCE,
        })

        start = today - dt.timedelta(days=7)

        while start <= end:
            stop = min(
                start + dt.timedelta(days=29),
                end
            )

            url = (
                f"{BASE}/api/v2/Calendar/previews/from/"
                f"{start.month}-{start.day}-{start.year}/to/"
                f"{stop.month}-{stop.day}-{stop.year}"
            )

            print(
                f"[schedule] Fetching {start} to {stop}"
            )

            try:
                response = session.get(url, timeout=40)
                response.raise_for_status()
                payload = response.json()

            except Exception as exc:
                print(
                    f"[schedule] Request failed: {exc}",
                    file=sys.stderr
                )
                start = stop + dt.timedelta(days=1)
                continue

            if isinstance(payload, list):
                for day in payload:
                    if not isinstance(day, dict):
                        continue

                    events = day.get("events", [])

                    if isinstance(events, list):
                        for event in events:
                            if not isinstance(event, dict):
                                continue

                            identifier = event.get("id")

                            if identifier is None:
                                identifier = json.dumps(
                                    event,
                                    sort_keys=True,
                                    default=str
                                )

                            if identifier not in seen:
                                seen.add(identifier)
                                all_events.append(event)

            elif isinstance(payload, dict):
                events = payload.get("events", [])

                if isinstance(events, list):
                    for event in events:
                        if isinstance(event, dict):
                            identifier = event.get("id")

                            if identifier is None:
                                identifier = json.dumps(
                                    event,
                                    sort_keys=True,
                                    default=str
                                )

                            if identifier not in seen:
                                seen.add(identifier)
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

    parser.add_argument(
        "--days",
        type=int,
        default=370
    )

    args = parser.parse_args()

    global_source = args.base.rstrip("/")
    global SOURCE
    SOURCE = global_source + "/calendar"

    output = Path(args.out)

    try:
        old = json.loads(output.read_text()) if output.exists() else {}
    except Exception:
        old = {}

    try:
        events = fetch_games(args.days)

        print(
            f"\n[schedule] Found {len(events)} calendar events."
        )

        if events:
            print("\n===== FIRST RAW CALENDAR EVENT =====")
            print(
                json.dumps(
                    events[0],
                    indent=2,
                    ensure_ascii=False,
                    default=str
                )
            )
            print("===== END RAW EVENT =====\n")

        games = []
        seen = set()

        for event in events:
            game = parse_event(event)

            if not game:
                continue

            key = (
                game["date"],
                game["sport_key"],
                game["opponent"],
                game["home"],
                game["time"],
            )

            if key not in seen:
                seen.add(key)
                games.append(game)

        print(
            f"[schedule] Found {len(events)} calendar events; "
            f"{len(games)} usable games."
        )

        if not games:
            raise ValueError(
                "No games were returned by the calendar parser."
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
                "games": sport_games,
            })

        home_games = [
            game for game in games
            if game["home"]
        ]

        new_data = {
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
                new_data,
                indent=2,
                ensure_ascii=False
            ) + "\n",
            encoding="utf-8"
        )

        print(
            f"[schedule] Successfully saved {len(games)} games."
        )

        print(
            f"[schedule] Home games: {len(home_games)}"
        )

        for sport in sports:
            count = sum(
                1 for game in sport["games"]
                if game["home"]
            )

            print(
                f"[schedule] {sport['name']}: "
                f"{count} home games"
            )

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
                json.dumps(old, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8"
            )

            print(
                "[schedule] Preserved previous working schedule."
            )

        return 1


if __name__ == "__main__":
    sys.exit(main())
