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
        first = sport_games[0]

        sports.append({
            "key": key,
            "name": first["sport"],
            "gender": first["gender"],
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

    # One next upcoming home game per sport
    next_by_sport = {}

    for game in home_games:
        key = game["sport_key"]

        if key not in next_by_sport:
            next_by_sport[key] = game

    next_home_games = sorted(
        next_by_sport.values(),
        key=sort_key
    )

    # Include sports with no scheduled games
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

    # Format dates
    for game in games:
        game.pop("home_known", None)

        iso = game["date"]
        d = dt.date.fromisoformat(iso)

        game["date"] = f"{d.strftime('%B')} {d.day}"
        game["date_iso"] = iso

    # Build opponent tree
    teams = {}

    for g in games:
        if not g.get("tricode"):
            continue

        school = g["team"][
            : -len(g["nickname"])
        ].strip()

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
        "sports": sports,
        "home_games": home_games,
        "next_home_games": next_home_games,
        "teams": teams,
    }


# ============================================================
# FIND THE NEXT OVERALL HOME GAME
# ============================================================

def get_next_home_game(schedule):
    """Find the next upcoming home game, starting today."""

    today = dt.datetime.now(TZ).date()

    home_games = schedule.get("home_games", [])

    upcoming = []

    for game in home_games:
        game_date = game.get("date_iso")

        if not game_date:
            continue

        parsed_date = dt.date.fromisoformat(game_date)

        if parsed_date >= today:
            upcoming.append(game)

    upcoming.sort(key=sort_key)

    return upcoming[0] if upcoming else None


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

        # ====================================================
        # CHECK TODAY'S DATE
        # ====================================================

        today = dt.datetime.now(TZ).date()

        today_games = [
            game for game in schedule["home_games"]
            if game.get("date_iso") == today.isoformat()
        ]

        print("\n===== TODAY'S SCHEDULE CHECK =====")
        print(f"Today's date: {today}")

        if today_games:
            print("A home game is scheduled today!")

            for game in today_games:
                print(
                    f"{game['sport']}: "
                    f"{game['opponent']} - {game['time']}"
                )

        else:
            print("No home games scheduled today.")

        # ====================================================
        # FIND NEXT OVERALL HOME GAME
        # ====================================================

        next_game = get_next_home_game(schedule)

        if next_game:
            print("\n===== NEXT HOME GAME =====")

            print(f"Sport: {next_game['sport']}")
            print(f"Opponent: {next_game['opponent']}")
            print(f"Date: {next_game['date']}")
            print(f"Time: {next_game['time']}")
            print(f"Venue: {next_game['venue']}")
            print(f"Location: {next_game['city']}")

        else:
            print("\nNo upcoming home games found.")

        # ====================================================
        # ORIGINAL SCHEDULE SUMMARY
        # ====================================================

        for name in sorted(_missing_nicknames):
            print(
                f"[schedule] no nickname for: {name}",
                file=sys.stderr
            )

        print("\n===== SCHEDULE SUMMARY =====")

        print(f"Total games: {len(games)}")

        print(f"Sports: {len(schedule['sports'])}")

        print(f"Home games: {len(schedule['home_games'])}")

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

        # Keep old timestamp when nothing changed
        if old and old.get("generated_at"):
            a = {
                k: v for k, v in old.items()
                if k != "generated_at"
            }

            b = {
                k: v for k, v in schedule.items()
                if k != "generated_at"
            }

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
