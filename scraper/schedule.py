
# ============================================================
# FIND THE NEXT OVERALL HOME GAME (AFTER TODAY)
# ============================================================

def get_next_home_game(schedule):
    """Find the next upcoming home game strictly after today."""

    today = dt.datetime.now(TZ).date()

    home_games = schedule.get("home_games", [])

    upcoming = []

    for game in home_games:
        game_date = game.get("date_iso")

        if not game_date:
            continue

        parsed_date = dt.date.fromisoformat(game_date)

        # Skip today and all past games
        if parsed_date > today:
            upcoming.append(game)

    # Sort by date and time
    upcoming.sort(key=sort_key)

    # Return the earliest upcoming home game
    return upcoming[0] if upcoming else None


# ============================================================
# DISPLAY THE NEXT OVERALL HOME GAME
# ============================================================

today = dt.datetime.now(TZ).date()

next_game = get_next_home_game(schedule)

print("\n===== NEXT HOME GAME =====")

print(f"Today's date: {today.strftime('%B')} {today.day}")

if next_game:

    print("\nNEXT UPCOMING HOME GAME")

    print(f"Sport: {next_game['sport']}")
    print(f"Opponent: {next_game['opponent']}")
    print(f"Date: {next_game['date']}")
    print(f"Time: {next_game['time']}")
    print(f"Venue: {next_game['venue']}")
    print(f"Location: {next_game['city']}")

else:

    print("\nNo upcoming home games found.")
