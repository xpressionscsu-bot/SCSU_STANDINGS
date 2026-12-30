
def build_schedule(games):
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
        first_game = sport_games[0]

        sports.append({
            "key": key,
            "name": first_game["sport"],
            "gender": first_game["gender"],
            "status": "ok",
            "game_count": len(sport_games),
            "home_count": sum(
                1 for g in sport_games if g["home"]
            ),
            "games": sport_games,
        })

    home_games = [
        game for game in games
        if game["home"] and game["home_known"]
    ]

    home_games.sort(key=sort_key)

    # Include sports with no scheduled games.
    known_sports = {}

    for key, name, gender in SPORTS.values():
        known_sports[key] = {
            "key": key,
            "name": name,
            "gender": gender,
            "status": "ok",
            "game_count": len(by_sport.get(key, [])),
            "home_count": sum(
                1 for g in by_sport.get(key, [])
                if g["home"]
            ),
            "games": by_sport.get(key, []),
        }

    for sport in sports:
        known_sports[sport["key"]] = sport

    sports = sorted(
        known_sports.values(),
        key=lambda s: s["name"]
    )

    today_date = dt.datetime.now(TZ).date()
    today_iso = today_date.isoformat()

    # Format dates and add today/tomorrow labels.
    for game in games:
        game.pop("home_known", None)

        iso = game["date"]
        d = dt.date.fromisoformat(iso)

        game["date"] = f"{d.strftime('%B')} {d.day}"
        game["date_iso"] = iso

        delta = (d - today_date).days

        game["is_today"] = delta == 0

        game["day_label"] = (
            "Today" if delta == 0
            else "Tomorrow" if delta == 1
            else ""
        )

    # Find the next scheduled game.
    def first(lst):
        for g in lst:
            if g["date_iso"] >= today_iso:
                return g

        return None

    # Calculate next home game separately for every sport.
    # Today's games are intentionally excluded.
    next_home_games = {}

    for sport in sports:

        sport_games = sport["games"]

        sport["next_game"] = first(sport_games)

        upcoming_home_games = [
            game for game in sport_games
            if game.get("home") is True
            and game.get("date_iso", "") > today_iso
        ]

        upcoming_home_games.sort(key=sort_key)

        next_home = (
            upcoming_home_games[0]
            if upcoming_home_games
            else None
        )

        sport["next_home_game"] = next_home

        # Use sport key instead of numbered array indexes.
        if next_home is not None:
            next_home_games[sport["key"]] = next_home

    # Sort named entries by upcoming game date.
    next_home_games = dict(
        sorted(
            next_home_games.items(),
            key=lambda item: sort_key(item[1])
        )
    )

    # Opponent lookup tree.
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
        "today": today_iso,
        "sports": sports,
        "home_games": home_games,
        "next_game": first(games),

        # Named next home game for every sport.
        "next_home_games": next_home_games,

        "teams": teams,
    }
