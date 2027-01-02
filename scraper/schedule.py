#!/usr/bin/env python3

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
CALENDAR_URL = f"{BASE}/calendar"
DEFAULT_DAYS = 150
TZ = ZoneInfo("America/Chicago")

UA = (
    "Mozilla/5.0 (compatible; "
    "SCSUStandingsSchedule/2.0)"
)

# All current SCSU varsity sports
SPORTS = {
    "MBB": ("mens-basketball", "Men's Basketball", "men"),
    "MHOCKEY": ("mens-ice-hockey", "Men's Hockey", "men"),
    "BASE": ("baseball", "Baseball", "men"),
    "BSB": ("baseball", "Baseball", "men"),
    "MXC": ("mens-cross-country", "Men's Cross Country", "men"),
    "MGOLF": ("mens-golf", "Men's Golf", "men"),
    "MSOC": ("mens-soccer", "Men's Soccer", "men"),
    "MSWIM": ("mens-swimming", "Men's Swim & Dive", "men"),
    "MSD": ("mens-swimming", "Men's Swim & Dive", "men"),
    "WREST": ("wrestling", "Wrestling", "men"),
    "WRES": ("wrestling", "Wrestling", "men"),

    "WBB": ("womens-basketball", "Women's Basketball", "women"),
    "WHOCKEY": ("womens-ice-hockey", "Women's Hockey", "women"),
    "WXC": ("womens-cross-country", "Women's Cross Country", "women"),
    "WGOLF": ("womens-golf", "Women's Golf", "women"),
    "WNORDIC": ("nordic-skiing", "Nordic Ski", "women"),
    "NORDIC": ("nordic-skiing", "Nordic Ski", "women"),
    "WSOC": ("womens-soccer", "Women's Soccer", "women"),
    "SB": ("softball", "Softball", "women"),
    "SOFT": ("softball", "Softball", "women"),
    "WSWIM": ("womens-swimming", "Women's Swim & Dive", "women"),
    "WSD": ("womens-swimming", "Women's Swim & Dive", "women"),
    "WTEN": ("womens-tennis", "Women's Tennis", "women"),
    "WTENNIS": ("womens-tennis", "Women's Tennis", "women"),
    "WTF": ("womens-track", "Women's Track & Field", "women"),
    "WTRACK": ("womens-track", "Women's Track & Field", "women"),
    "VB": ("volleyball", "Volleyball", "women"),
    "WVB": ("volleyball", "Volleyball", "women"),
}

VENUES = {
    "mens-basketball": "Halenbeck Hall",
    "womens-basketball": "Halenbeck Hall",
    "mens-ice-hockey": "Herb Brooks National Hockey Center",
    "womens-ice-hockey": "Herb Brooks National Hockey Center",
    "wrestling": "Halenbeck Hall",
    "volleyball": "Halenbeck Hall",
}

HOME_CITY = "St. Cloud, Minn."

# Opponent name (as scsuhuskies.com writes it) -> (school, nickname, tricode).
# Add a line here if the scraper prints "no nickname for ..." in the log.
TEAMS = {
    # NCHC / men's hockey
    "Alaska": ("Alaska Fairbanks", "Nanooks", "UAF"),
    "Colorado College": ("Colorado College", "Tigers", "CCO"),
    "Denver": ("Denver", "Pioneers", "DEN"),
    "Miami": ("Miami (Ohio)", "RedHawks", "MIA"),
    "Omaha": ("Omaha", "Mavericks", "UNO"),
    "Western Michigan": ("Western Michigan", "Broncos", "WMU"),
    "North Dakota": ("North Dakota", "Fighting Hawks", "UND"),
    "Arizona State": ("Arizona State", "Sun Devils", "ASU"),
    # WCHA / women's hockey
    "Minnesota": ("Minnesota", "Golden Gophers", "MIN"),
    "Ohio State": ("Ohio State", "Buckeyes", "OSU"),
    "Wisconsin": ("Wisconsin", "Badgers", "WIS"),
    "Lindenwood": ("Lindenwood", "Lions", "LIN"),
    # Shared
    "St. Thomas": ("St. Thomas", "Tommies", "UST"),
    "Minnesota State": ("Minnesota State", "Mavericks", "MNS"),
    "Minnesota Duluth": ("Minnesota Duluth", "Bulldogs", "UMD"),
    "Bemidji State": ("Bemidji State", "Beavers", "BSU"),
    # NSIC and other opponents
    "Augustana": ("Augustana (S.D.)", "Vikings", "AUG"),
    "Concordia-St. Paul": ("Concordia-St. Paul", "Golden Bears", "CSP"),
    "Jamestown": ("Jamestown", "Jimmies", "JAM"),
    "Minnesota Crookston": ("Minnesota Crookston", "Golden Eagles", "UMC"),
    "Minot State": ("Minot State", "Beavers", "MNO"),
    "MSU Moorhead": ("Minnesota State Moorhead", "Dragons", "MSM"),
    "Northern State": ("Northern State", "Wolves", "NSU"),
    "Sioux Falls": ("Sioux Falls", "Cougars", "USF"),
    "Southwest Minnesota State": ("Southwest Minnesota State", "Mustangs", "SMS"),
    "UMary": ("University of Mary", "Marauders", "UMY"),
    "Wayne State": ("Wayne State (Neb.)", "Wildcats", "WSC"),
    "Winona State": ("Winona State", "Warriors", "WSU"),
    "Upper Iowa": ("Upper Iowa", "Peacocks", "UIU"),
    "Parkside": ("Wisconsin-Parkside", "Rangers", "PAR"),
    "Ripon (WI)": ("Ripon", "Red Hawks", "RIP"),
    "UC Colorado Springs": ("UC Colorado Springs", "Mountain Lions", "UCS"),
    "CSU-Pueblo": ("CSU Pueblo", "ThunderWolves", "PUE"),
    "Dominican New York": ("Dominican (N.Y.)", "Chargers", "DOM"),
    "Wheeling": ("Wheeling", "Cardinals", "WHL"),
    "Catawba": ("Catawba", "Indians", "CAT"),
}
_TEAMS_LC = {k.lower(): v for k, v in TEAMS.items()}
_missing_nicknames = set()


def team_info(opponent):
    """-> (full team name, nickname, tricode) or ("", "", "")."""
    hit = _TEAMS_LC.get(opponent.lower())
    if not hit:
        return "", "", ""
    return f"{hit[0]} {hit[1]}", hit[1], hit[2]


# Sports where the "opponent" is really a meet / invitational
MEET_SPORTS = {
    "mens-swimming", "womens-swimming", "womens-track", "mens-track",
    "mens-cross-country", "womens-cross-country",
    "mens-golf", "womens-golf", "nordic-skiing",
}
EVENT_RE = re.compile(
    r"championship|invit|classic|tournament|playoff|regional|duals|"
    r"quarterfinal|semifinal|first round|final faceoff|\bopen\b|"
    r"early bird|final four|national|\bncaa\b",
    re.I,
)


def clean(value):
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip()


def now_iso():
    return (
        dt.datetime.now(dt.timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def sport_info(sport):
    if isinstance(sport, dict):
        abbreviation = clean(sport.get("abbreviation")).upper()
        name = clean(sport.get("title"))
    else:
        abbreviation = ""
        name = clean(sport)

    if abbreviation in SPORTS:
        key, official_name, gender = SPORTS[abbreviation]
        return key, official_name, gender

    for key, official_name, gender in SPORTS.values():
        if name.lower() == official_name.lower():
            return key, official_name, gender

    key = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")

    gender = ""
    if name.lower().startswith("men"):
        gender = "men"
    elif name.lower().startswith("women"):
        gender = "women"

    return key, name or "Other", gender


def parse_time(event):
    t = _parse_time(event)
    if not t or t.upper() in ("TBD", "TBA", "TBA/TBD"):
        return "TBD"
    return t


def time_minutes(t):
    m = re.match(r"(\d{1,2}):(\d{2}) ([AP])M", t or "")
    if not m:
        return None
    h = int(m.group(1)) % 12 + (12 if m.group(3) == "P" else 0)
    return h * 60 + int(m.group(2))


def start_iso(date, t):
    mins = time_minutes(t)
    if mins is None:
        return None
    d = dt.datetime.fromisoformat(date) + dt.timedelta(minutes=mins)
    return d.replace(tzinfo=TZ).isoformat()


def sort_key(g):
    m = time_minutes(g["time"])
    return (g["date"], 9999 if m is None else m, g["sport"])


def _parse_time(event):
    value = clean(event.get("time"))

    if not value:
        date_value = clean(event.get("date"))
        match = re.search(
            r"T(\d{2}):(\d{2})",
            date_value
        )

        if match:
            hour = int(match.group(1))
            minute = match.group(2)

            if hour == 0 and minute == "00":
                return None

            return (
                f"{(hour % 12) or 12}:"
                f"{minute} "
                f"{'PM' if hour >= 12 else 'AM'}"
            )

        return None

    match = re.search(
        r"(\d{1,2})(?::(\d{2}))?\s*"
        r"([AP])\.?\s*M\.?",
        value,
        re.I
    )

    if not match:
        return value

    hour = int(match.group(1))
    minute = match.group(2) or "00"
    period = match.group(3).upper()

    return f"{hour}:{minute} {period}M"


def parse_home(event):
    indicator = clean(
        event.get("locationIndicator")
    ).upper()

    at_vs = clean(
        event.get("atVs")
    ).lower()

    neutral = event.get("neutralHometeam")

    if indicator == "H":
        return True

    if indicator == "A":
        return False

    if indicator in ("N", "NEUTRAL"):
        return False

    if at_vs in ("vs", "vs."):
        if neutral:
            return False
        return True

    if at_vs == "at":
        return False

    return None


def parse_event(event):
    if not isinstance(event, dict):
        return None

    date_value = clean(event.get("date"))

    match = re.match(
        r"(\d{4}-\d{2}-\d{2})",
        date_value
    )

    if not match:
        return None

    game_date = match.group(1)

    sport = event.get("sport") or {}
    key, name, gender = sport_info(sport)

    opponent_data = event.get("opponent") or {}

    if isinstance(opponent_data, dict):
        opponent = clean(
            opponent_data.get("title")
        )
    else:
        opponent = clean(opponent_data)

    if not opponent:
        opponents = event.get("opponents")

        if isinstance(opponents, list):
            names = [
                clean(x.get("title"))
                for x in opponents
                if isinstance(x, dict)
            ]
            opponent = ", ".join(x for x in names if x)

    if not opponent:
        opponent = clean(event.get("eventName"))

    if not opponent:
        return None

    home = parse_home(event)

    facility = event.get("facility") or {}

    venue = ""
    if isinstance(facility, dict):
        venue = clean(facility.get("title"))

    if not venue and home:
        venue = VENUES.get(key, "")

    location = clean(event.get("location"))

    # A "home" game played in another city is a neutral-site event
    neutral_site = bool(
        home and location and "cloud" not in location.lower()
    )
    if neutral_site:
        home = False

    if home:
        city = location or HOME_CITY
    else:
        city = location

    state = clean(
        event.get("gameStateDisplay")
    ).upper()

    final = state == "GAMECOMPLETE"

    if final:
        return None

    is_event = key in MEET_SPORTS or bool(EVENT_RE.search(opponent))
    t = parse_time(event)

    team, nickname, tricode = ("", "", "")
    if not is_event:
        team, nickname, tricode = team_info(opponent)
        if not team:
            _missing_nicknames.add(opponent)

    return {
        "date": game_date,
        "time": t,
        "start": start_iso(game_date, t),
        "type": "event" if is_event else "game",
        "location": (
            "home" if home else ("neutral" if neutral_site else "away")
        ),
        "opponent": opponent,
        "team": team,
        "nickname": nickname,
        "tricode": tricode,
        "venue": venue,
        "city": city,
        "home": bool(home),
        "conference": bool(event.get("conference", False)),
        "sport": name,
        "sport_key": key,
        "gender": gender,
        "final": final,
        "home_known": home is not None,
    }


def fetch_day(session, date):
    url = (
        f"{BASE}/api/v2/Calendar/at/"
        f"{date.isoformat()}"
    )

    response = session.get(
        url,
        timeout=30
    )

    response.raise_for_status()

    data = response.json()

    if not isinstance(data, list):
        raise ValueError(
            f"Unexpected API response for {date}"
        )

    return data


def fetch_games(days):
    session = requests.Session()

    session.headers.update({
        "User-Agent": UA,
        "Accept": "application/json",
        "Referer": CALENDAR_URL,
    })

    today = dt.datetime.now(TZ).date()

    games = []
    seen = set()
    raw_count = 0

    for offset in range(days + 1):
        date = today + dt.timedelta(days=offset)

        print(
            f"[schedule] Fetching {date}",
            file=sys.stderr
        )

        events = None
        last_exc = None
        for attempt in range(3):
            try:
                events = fetch_day(session, date)
                break
            except Exception as exc:
                last_exc = exc
                time.sleep(1.5 * (attempt + 1))

        if events is None:
            raise RuntimeError(
                f"Calendar API failed for {date}: {last_exc}"
            ) from last_exc

        raw_count += len(events)

        for event in events:
            game = parse_event(event)

            if not game:
                continue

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

        time.sleep(0.05)

    games.sort(key=sort_key)
    mark_series_conference(games)

    print(
        f"[schedule] Raw events: {raw_count}",
        file=sys.stderr
    )

    print(
        f"[schedule] Usable games: {len(games)}",
        file=sys.stderr
    )

    return games


def mark_series_conference(games):
    """The API sometimes flags only some games of a series as conference.
    Back-to-back games vs the same opponent share the flag."""
    groups = {}
    for g in games:
        if g["type"] == "game":
            groups.setdefault((g["sport_key"], g["opponent"]), []).append(g)
    for lst in groups.values():
        lst.sort(key=lambda g: g["date"])
        series = [lst[0]]
        for g in lst[1:] + [None]:
            prev = dt.date.fromisoformat(series[-1]["date"])
            if g and (dt.date.fromisoformat(g["date"]) - prev).days <= 4:
                series.append(g)
                continue
            flag = any(x["conference"] for x in series)
            for x in series:
                x["conference"] = flag
            series = [g] if g else []


def next_game_logo(game):
    code = game.get("tricode")
    if not code:
        return ""
    return f"D:\\HOCKEY\\Images\\NEXT GAME\\LOGOS\\{code}.png"


def team_color(game):
    """Path to the team-color image, named by school in capitals."""
    if not game.get("team"):
        return ""
    name = game["team"][: -len(game["nickname"])].strip()
    name = re.sub(r"\s*\(.*?\)", "", name).upper()
    return f"D:\\HOCKEY\\Images\\TEAM COLORS\\{name}.png"


def build_schedule(games):
    today_date = dt.datetime.now(TZ).date()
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
        first = sport_games[0]

        sports.append({
            "key": key,
            "name": first["sport"],
            "gender": first["gender"],
            "status": "ok",
            "game_count": len(sport_games),
            "home_count": sum(1 for g in sport_games if g["home"]),
            "games": sport_games,
        })

    home_games = [
        game for game in games
        if game["home"] and game["home_known"]
    ]

    home_games.sort(key=sort_key)

    # One next upcoming home game per sport
    next_home_games = []
    next_by_sport = {}

    for game in home_games:
        key = game["sport_key"]

        # "next home game" skips games happening today
        if game["date"] <= today_date.isoformat():
            continue

        if key not in next_by_sport:
            next_by_sport[key] = game

    # Keyed by sport (mens-ice-hockey, womens-basketball, ...), soonest first
    next_home_games = {
        g["sport_key"]: g
        for g in sorted(next_by_sport.values(), key=sort_key)
    }

    # Include sports with no scheduled games in the output
    known_sports = {}

    for key, name, gender in SPORTS.values():
        known_sports[key] = {
            "key": key,
            "name": name,
            "gender": gender,
            "status": "ok",
            "game_count": len(by_sport.get(key, [])),
            "home_count": sum(
                1 for g in by_sport.get(key, []) if g["home"]
            ),
            "games": by_sport.get(key, []),
        }

    for sport in sports:
        known_sports[sport["key"]] = sport

    sports = sorted(
        known_sports.values(),
        key=lambda s: s["name"]
    )

    # Remove internal parser field; make `date` read like "January 23"
    # (the sortable ISO date is kept in `date_iso`)
    for game in games:
        game.pop("home_known", None)
        iso = game["date"]
        d = dt.date.fromisoformat(iso)
        game["date"] = f"{d.strftime('%B')} {d.day}"
        game["date_iso"] = iso
        delta = (d - today_date).days
        game["is_today"] = delta == 0
        game["day_label"] = (
            "Today" if delta == 0 else "Tomorrow" if delta == 1 else ""
        )

    # Next home game for every sport (games today are skipped)
    def first(lst):
        for g in lst:
            if g["date_iso"] > today_date.isoformat():
                return g
        return None

    def with_logo(g):
        if g is None:
            return None
        return {
            **g,
            "next_game_logo": next_game_logo(g),
            "team_color": team_color(g),
        }

    for sport in sports:
        sport["next_home_game"] = with_logo(first(
            [g for g in sport["games"] if g["home"]]
        ))

    next_home_games = {
        k: with_logo(g) for k, g in next_home_games.items()
    }

    # Next 3 home games for each hockey team (skips games today)
    def short(game):
        d = dt.date.fromisoformat(game["date_iso"])
        if game["team"]:
            name = game["team"][: -len(game["nickname"])].strip()
        else:
            name = game["opponent"]
        name = re.sub(r"\s*\(.*?\)", "", name)  # "Miami (Ohio)" -> "Miami"
        name = name.upper()
        return {
            "date": f"{d.strftime('%b').upper()} {d.day}",
            "time": f"@ {game['time']}",
            "team": name,
            "logo": f"D:\\HOCKEY\\Images\\TEAM LOGO\\{name}.png",
        }

    hockey_next_home_games = {}
    for label, key in (
        ("mens-hockey", "mens-ice-hockey"),
        ("womens-hockey", "womens-ice-hockey"),
    ):
        hockey_next_home_games[label] = [
            short(g)
            for g in games
            if g["sport_key"] == key
            and g["home"]
            and g["date_iso"] > today_date.isoformat()
        ][:3]

    # Tree of every opponent: tricode -> school, nickname, sports faced
    teams = {}
    for g in games:
        if not g.get("tricode"):
            continue
        school = g["team"][: -len(g["nickname"])].strip()
        t = teams.setdefault(g["tricode"], {
            "name": g["opponent"],
            "school": school,
            "nickname": g["nickname"],
            "team": g["team"],
            "sports": [],
        })
        if g["sport_key"] not in t["sports"]:
            t["sports"].append(g["sport_key"])
    teams = dict(sorted(teams.items()))

    return {
        "generated_at": now_iso(),
        "source": f"{BASE}/calendar",
        "status": "ok",
        "timezone": "America/Chicago",
        "today": today_date.isoformat(),
        "sports": sports,
        "home_games": home_games,
        "next_home_games": next_home_games,
        "hockey_next_home_games": hockey_next_home_games,
        "teams": teams,
    }


def main():
    global BASE

    parser = argparse.ArgumentParser(
        description="SCSU all-sports schedule scraper"
    )

    parser.add_argument(
        "--out",
        default="site/schedule.json"
    )

    parser.add_argument(
        "--days",
        type=int,
        default=DEFAULT_DAYS
    )

    parser.add_argument(
        "--base",
        default=BASE
    )

    args = parser.parse_args()

    BASE = args.base.rstrip("/")
    out = Path(args.out)

    try:
        old = json.loads(
            out.read_text(encoding="utf-8")
        ) if out.exists() else {}

    except Exception:
        old = {}

    print(
        f"[schedule] Opening {BASE}/calendar",
        file=sys.stderr
    )

    try:
        games = fetch_games(args.days)

        if not games:
            raise ValueError(
                "No usable games were returned by the parser"
            )

        unknown = [
            g for g in games
            if not g["home_known"]
        ]

        if unknown:
            examples = unknown[:5]

            raise ValueError(
                "Home/away information is missing for "
                f"{len(unknown)} events. Examples: "
                + json.dumps(
                    examples,
                    ensure_ascii=False
                )
            )

        schedule = build_schedule(games)

        for name in sorted(_missing_nicknames):
            print(f"[schedule] no nickname for: {name}", file=sys.stderr)

        print("\n===== SCHEDULE SUMMARY =====")

        print(f"Total games: {len(games)}")

        print(
            f"Sports: {len(schedule['sports'])}"
        )

        print(
            f"Home games: {len(schedule['home_games'])}"
        )

        print(
            f"Next home games: "
            f"{len(schedule['next_home_games'])}"
        )

        for sport in schedule["sports"]:
            home_count = sum(
                1 for g in sport["games"]
                if g["home"]
            )

            print(
                f"{sport['name']}: "
                f"{len(sport['games'])} total, "
                f"{home_count} home"
            )

        out.parent.mkdir(
            parents=True,
            exist_ok=True
        )

        # Keep the old timestamp when nothing changed, so the workflow
        # doesn't make a commit every day.
        if old and old.get("generated_at"):
            a = {k: v for k, v in old.items() if k != "generated_at"}
            b = {k: v for k, v in schedule.items() if k != "generated_at"}
            if a == b:
                schedule["generated_at"] = old["generated_at"]

        temp = out.with_suffix(
            out.suffix + ".tmp"
        )

        temp.write_text(
            json.dumps(
                schedule,
                indent=2,
                ensure_ascii=False
            ) + "\n",
            encoding="utf-8"
        )

        temp.replace(out)

        print(
            f"\n[schedule] Successfully wrote {out}"
        )

    except Exception as exc:
        print(
            f"\n[schedule] ERROR: {exc}",
            file=sys.stderr
        )

        if old.get("sports"):
            old["status"] = "stale"

            for sport in old["sports"]:
                sport["status"] = "stale"

            old["error"] = str(exc)[:500]

            out.write_text(
                json.dumps(
                    old,
                    indent=2,
                    ensure_ascii=False
                ) + "\n",
                encoding="utf-8"
            )

            print(
                "[schedule] Preserved previous working schedule.",
                file=sys.stderr
            )

        sys.exit(1)


if __name__ == "__main__":
    main()
