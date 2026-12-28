"""Small command-line interface for athlete profiles and their sessions."""

import argparse


def main(argv=None):
    parser = argparse.ArgumentParser(description="Manage athlete profiles and workout history")
    commands = parser.add_subparsers(dest="command", required=True)

    create_parser = commands.add_parser("create", help="Create an athlete profile")
    create_parser.add_argument("--name", required=True)
    create_parser.add_argument("--age", type=int)
    create_parser.add_argument("--height-cm", type=float)
    create_parser.add_argument("--weight-kg", type=float)

    update_parser = commands.add_parser("update", help="Update an existing athlete profile")
    update_parser.add_argument("--athlete-id", type=int, required=True)
    update_parser.add_argument("--name")
    update_parser.add_argument("--age", type=int)
    update_parser.add_argument("--height-cm", type=float)
    update_parser.add_argument("--weight-kg", type=float)
    update_parser.add_argument("--clear-age", action="store_true")
    update_parser.add_argument("--clear-height", action="store_true")
    update_parser.add_argument("--clear-weight", action="store_true")

    commands.add_parser("list", help="List athlete profiles")

    sessions_parser = commands.add_parser("sessions", help="List an athlete's workout sessions")
    sessions_parser.add_argument("--athlete-id", type=int, required=True)

    assign_parser = commands.add_parser(
        "assign", help="Explicitly assign an existing session to an athlete"
    )
    assign_parser.add_argument("--session-id", type=int, required=True)
    assign_parser.add_argument("--athlete-id", type=int, required=True)

    args = parser.parse_args(argv)

    if args.command == "create":
        from .data_logger import create_athlete

        athlete_id = create_athlete(
            args.name,
            age=args.age,
            height_cm=args.height_cm,
            weight_kg=args.weight_kg,
        )[0]
        print(f"Created athlete_id={athlete_id}.")
        return

    if args.command == "update":
        from .data_logger import update_athlete

        values = {}
        if args.name is not None:
            values["athlete_name"] = args.name
        if args.age is not None or args.clear_age:
            values["age"] = None if args.clear_age else args.age
        if args.height_cm is not None or args.clear_height:
            values["height_cm"] = None if args.clear_height else args.height_cm
        if args.weight_kg is not None or args.clear_weight:
            values["weight_kg"] = None if args.clear_weight else args.weight_kg
        if not values:
            parser.error("update requires at least one profile field or --clear-* option")
        updated = update_athlete(args.athlete_id, **values)
        if updated:
            print(f"Updated athlete_id={args.athlete_id}.")
        else:
            print(f"No profile fields changed for athlete_id={args.athlete_id}.")
        return

    if args.command == "assign":
        from .data_logger import assign_workout_session_to_athlete

        updated = assign_workout_session_to_athlete(args.session_id, args.athlete_id)
        if updated:
            print(
                f"Assigned session_id={args.session_id} to athlete_id={args.athlete_id}."
            )
        else:
            print("No session row was changed; check the IDs or current assignment.")
        return

    from .queries import get_sessions_by_athlete, list_athletes

    if args.command == "list":
        athletes = list_athletes(order_by="athlete_name")
        for athlete in athletes:
            print(
                f"{athlete['athlete_id']}: {athlete['athlete_name']} "
                f"(age={athlete['age']}, height_cm={athlete['height_cm']}, "
                f"weight_kg={athlete['weight_kg']})"
            )
        if not athletes:
            print("No athletes found.")
        return

    sessions = get_sessions_by_athlete(args.athlete_id)
    for workout in sessions:
        print(
            f"session_id={workout['session_id']} "
            f"exercise={workout['exercise_name']} arm={workout['selected_arm']} "
            f"start={workout['start_time']} end={workout['end_time']}"
        )
    if not sessions:
        print(f"No workout sessions found for athlete_id={args.athlete_id}.")


if __name__ == "__main__":
    main()
