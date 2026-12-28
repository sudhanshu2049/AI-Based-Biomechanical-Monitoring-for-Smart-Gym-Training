"""Presentation helpers for the read-only Streamlit dashboard."""

from datetime import datetime

from src.database.data_logger import is_demo_athlete


ATHLETE_SELECTION_KEY = "selected_athlete_id"


def select_athlete_id(st_module, athletes, *, label, container=None):
    """Use one persisted athlete ID across all dashboard views without silent fallback."""
    container = container or st_module
    athlete_ids = [row["athlete_id"] for row in athletes]
    if not athlete_ids:
        return None

    had_selection = ATHLETE_SELECTION_KEY in st_module.session_state
    selected_id = st_module.session_state.get(ATHLETE_SELECTION_KEY)
    if selected_id is not None and selected_id not in athlete_ids:
        st_module.session_state[ATHLETE_SELECTION_KEY] = None
        selected_id = None
        had_selection = True
        container.warning(
            "The previously selected athlete is unavailable. Choose an athlete explicitly."
        )

    options = [None, *athlete_ids]
    index = options.index(selected_id) if had_selection else 1
    by_id = {row["athlete_id"]: row for row in athletes}

    def format_athlete(athlete_id):
        if athlete_id is None:
            return "Select an athlete"
        athlete = by_id[athlete_id]
        badge = " · DEMO / TEST" if is_demo_athlete(athlete) else ""
        return f"{athlete['athlete_name']}{badge} · ID {athlete_id}"

    return container.selectbox(
        label,
        options=options,
        index=index,
        placeholder="Select an athlete",
        format_func=format_athlete,
        key=ATHLETE_SELECTION_KEY,
    )


def scoped_sessions(history, athlete_id):
    """Return only valid session rows explicitly associated with the selected athlete."""
    return [
        row for row in history
        if row.get("athlete_id") == athlete_id and row.get("session_id") is not None
    ]


def session_label(row):
    """Build a readable label while keeping the actual session ID as the selector value."""
    started = row.get("start_time")
    if isinstance(started, datetime):
        started = started.strftime("%Y-%m-%d %H:%M")
    elif started is None:
        started = "Date unavailable"
    else:
        started = str(started)
    exercise = row.get("exercise_name") or "Workout"
    arm = row.get("selected_arm") or "arm unavailable"
    reps = row.get("repetition_count", 0)
    return f"{started} · {exercise} · {arm} · {reps} reps · Session {row['session_id']}"


def valid_session_selection(history, athlete_id, session_id):
    """Check that a selected ID belongs to the selected athlete's current filtered list."""
    return any(
        row.get("session_id") == session_id
        for row in scoped_sessions(history, athlete_id)
    )


def valid_comparison_selection(history, athlete_id, first_id, second_id):
    """Require two distinct session IDs from the same athlete-scoped option list."""
    if first_id == second_id:
        return False
    return (
        valid_session_selection(history, athlete_id, first_id)
        and valid_session_selection(history, athlete_id, second_id)
    )


def render_history_table(st, history, athlete_id):
    """Render already-filtered service rows without querying or calculating analytics."""
    if not history:
        st.info("No workout sessions match these filters.")
        return
    st.dataframe(
        [
            {
                "Session": session_label(row),
                "Session ID": row["session_id"],
                "Exercise": row.get("exercise_name"),
                "Arm": row.get("selected_arm"),
                "Started": row.get("start_time"),
                "Duration (seconds)": row.get("duration_seconds"),
                "Repetitions": row.get("repetition_count", 0),
            }
            for row in scoped_sessions(history, athlete_id)
        ],
        use_container_width=True,
        hide_index=True,
    )


def render_overview_metrics(st, overview):
    """Render values supplied by the Phase 3 athlete overview."""
    columns = st.columns(4)
    values = (
        ("Workout sessions", overview["total_workout_sessions"]),
        ("Completed repetitions", overview["total_completed_repetitions"]),
        ("Total workout time", f"{overview['total_workout_duration_seconds'] / 60:.1f} min"),
        (
            "Average ROM",
            "—" if overview["average_rom"] is None else f"{overview['average_rom']:.1f}°",
        ),
    )
    for column, (label, value) in zip(columns, values):
        column.metric(label, value)
    st.caption(
        f"ROM range: {overview['minimum_rom'] if overview['minimum_rom'] is not None else '—'}° to "
        f"{overview['maximum_rom'] if overview['maximum_rom'] is not None else '—'}° · "
        f"Average repetition duration: "
        f"{overview['average_repetition_duration_seconds'] if overview['average_repetition_duration_seconds'] is not None else '—'} s · "
        f"Most recent workout: {overview['most_recent_workout_date'] or '—'}"
    )
