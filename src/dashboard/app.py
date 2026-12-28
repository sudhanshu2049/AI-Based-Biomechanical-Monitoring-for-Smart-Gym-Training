"""Read-only Streamlit dashboard for athlete workout analytics."""

import logging
import math

import streamlit as st

from src.analytics import (
    analyze_bicep_curl_records,
    compare_athlete_sessions,
    get_athlete_digital_twin,
    get_athlete_overview,
    get_athlete_workout_history,
    get_live_workout_snapshot,
    get_session_analytics,
    get_athlete_imu_workout_history,
    get_session_imu_movement_analysis,
    get_session_max30100_analysis,
    compare_persisted_session_repetitions,
    calculate_pbs,
    get_session_fas,
    get_session_technique_risk,
    get_camera_imu_experiment,
)
from src.analytics.pbs_service import get_pbs_session_features
from src.database.queries import list_athletes
from src.database.data_logger import (
    DuplicateAthleteError,
    ProtectedDemoAthleteError,
    create_athlete,
    is_demo_athlete,
    update_athlete,
)
from src.dashboard.components import (
    ATHLETE_SELECTION_KEY,
    render_history_table,
    render_overview_metrics,
    select_athlete_id,
    scoped_sessions,
    session_label,
    valid_comparison_selection,
    valid_session_selection,
)
from src.dashboard.visualizations import (
    athlete_trend_figure,
    angle_measurement_figure,
    comparison_figures,
    imu_gyroscope_axes_figure,
    imu_magnitude_figure,
    max30100_measurement_figure,
    movement_phase_figure,
    pbs_component_figure,
    repetition_score_figures,
    shoulder_excursion_figure,
    technique_issue_figure,
    fas_component_figure,
    technique_risk_trend_figure,
    camera_imu_angle_figure,
    camera_imu_difference_figure,
)


LIVE_REFRESH_SECONDS = 5
EMPTY_ROSTER_REFRESH_SECONDS = 15
logger = logging.getLogger(__name__)


def _duration_source_caption(provenance):
    if not isinstance(provenance, dict):
        return "Duration source details are unavailable."
    counts = provenance.get("source_counts", {})
    reconstructed = counts.get("movement_phase_timestamp", 0)
    stored = counts.get("stored_record", 0)
    return (
        f"Duration inputs: {reconstructed} phase-reconstructed; "
        f"{stored} stored-value fallback(s). Original database durations are preserved."
    )


def _render_session_details(athlete_id, history):
    sessions = scoped_sessions(history, athlete_id)
    if not sessions:
        st.info("No sessions match the current filters.")
        return
    by_id = {row["session_id"]: row for row in sessions}
    selected_id = st.selectbox(
        "Workout session",
        options=list(by_id),
        format_func=lambda session_id: session_label(by_id[session_id]),
        key="detail_session_id",
    )
    if not valid_session_selection(history, athlete_id, selected_id):
        st.warning("That session is outside the selected athlete or current filters. Choose another session.")
        return
    try:
        analytics = get_session_analytics(athlete_id, selected_id)
    except Exception:
        st.error("Session details could not be loaded. Check the database connection and try again.")
        return
    if analytics is None:
        st.warning("This session is unavailable for the selected athlete.")
        return

    session = analytics["session"]
    duration_analysis = None
    if (session.get("exercise_name") or "").strip().casefold() == "bicep curl":
        duration_analysis = analyze_bicep_curl_records(
            athlete_id,
            session,
            analytics["repetitions"],
            analytics["biomechanical_measurements"],
        )
    st.subheader(session.get("exercise_name") or "Workout session")
    st.caption(
        f"Session {selected_id} · {session.get('selected_arm') or 'arm unavailable'} arm · "
        f"Started {session.get('start_time') or 'time unavailable'}"
    )
    metric_columns = st.columns(4)
    metric_columns[0].metric("Repetitions", analytics["repetition_count"])
    metric_columns[1].metric(
        "Average ROM",
        "—" if analytics["rom"]["average"] is None else f"{analytics['rom']['average']:.1f}°",
    )
    metric_columns[2].metric(
        "Minimum ROM",
        "—" if analytics["rom"]["minimum"] is None else f"{analytics['rom']['minimum']:.1f}°",
    )
    metric_columns[3].metric(
        "Maximum ROM",
        "—" if analytics["rom"]["maximum"] is None else f"{analytics['rom']['maximum']:.1f}°",
    )
    analyzed_duration_stats = (
        duration_analysis["repetition_duration_seconds"]
        if duration_analysis is not None
        else analytics["repetition_duration_seconds"]
    )
    duration_provenance = (
        duration_analysis["duration_provenance"]
        if duration_analysis is not None
        else {"source_counts": {"stored_record": analytics["repetition_count"]}}
    )
    duration_columns = st.columns(2)
    duration_columns[0].metric(
        "Analyzed mean repetition duration",
        "Unavailable" if analyzed_duration_stats["average"] is None
        else f"{analyzed_duration_stats['average']:.2f} s",
    )
    duration_columns[1].metric(
        "Original stored mean repetition duration",
        "Unavailable" if analytics["repetition_duration_seconds"]["average"] is None
        else f"{analytics['repetition_duration_seconds']['average']:.2f} s",
    )
    st.caption(_duration_source_caption(duration_provenance))
    if duration_analysis is not None:
        st.caption(duration_analysis["data_quality"]["duration_reconstruction_note"])
        duration_records = duration_provenance.get("repetitions", [])
        if duration_records:
            st.dataframe(
                [{
                    "Repetition": row.get("rep_number"),
                    "Analyzed duration (s)": row.get("analyzed_duration_seconds"),
                    "Original stored duration (s)": row.get("stored_duration_seconds"),
                    "Source": row.get("source"),
                } for row in duration_records],
                use_container_width=True,
                hide_index=True,
            )

    elbow_figure = angle_measurement_figure(
        analytics["elbow_angle_measurements"],
        angle_column="elbow_angle",
        title="Measured elbow angle",
        session_id=selected_id,
    )
    shoulder_figure = angle_measurement_figure(
        analytics["shoulder_angle_measurements"],
        angle_column="shoulder_angle",
        title="Measured shoulder angle",
        session_id=selected_id,
    )
    if elbow_figure is None:
        st.info("No timestamped elbow-angle measurements are available for this session.")
    else:
        st.plotly_chart(elbow_figure, use_container_width=True)
    if shoulder_figure is None:
        st.info("No timestamped shoulder-angle measurements are available for this session.")
    else:
        st.plotly_chart(shoulder_figure, use_container_width=True)

    phase_figure = movement_phase_figure(
        analytics["movement_phase_distribution"], session_id=selected_id
    )
    if phase_figure is not None:
        st.plotly_chart(phase_figure, use_container_width=True)
    else:
        st.info("No movement-phase measurements are available for this session.")

    if analytics["repetitions"]:
        st.subheader("Repetition records")
        st.dataframe(analytics["repetitions"], use_container_width=True, hide_index=True)
    _render_biomechanical_intelligence(athlete_id, analytics)
    _render_max30100_analysis(athlete_id, selected_id)


def _render_comparison(athlete_id, history):
    sessions = scoped_sessions(history, athlete_id)
    by_id = {row["session_id"]: row for row in sessions}
    if len(by_id) < 2:
        st.info("At least two sessions for this athlete must match the current filters to compare them.")
        return

    ids = list(by_id)
    first_id = st.selectbox(
        "First session",
        options=ids,
        format_func=lambda session_id: session_label(by_id[session_id]),
        key="comparison_first_session_id",
    )
    remaining_ids = [session_id for session_id in ids if session_id != first_id]
    second_id = st.selectbox(
        "Second session",
        options=remaining_ids,
        format_func=lambda session_id: session_label(by_id[session_id]),
        key="comparison_second_session_id",
    )
    if not valid_comparison_selection(history, athlete_id, first_id, second_id):
        st.warning("Choose two different sessions belonging to this athlete and matching the filters.")
        return

    try:
        result = compare_athlete_sessions(athlete_id, first_id, second_id)
    except Exception:
        st.error("The comparison could not be loaded. Check the database connection and try again.")
        return
    if result is None:
        st.warning("One or both sessions are unavailable for the selected athlete.")
        return

    first, second = result["first_session"], result["second_session"]
    st.subheader("Measured session values")
    left, right = st.columns(2)
    for column, session in ((left, first), (right, second)):
        column.markdown(f"**Session {session['session_id']} · {session.get('selected_arm') or 'arm unavailable'} arm**")
        column.metric("Total repetitions", session["total_repetitions"])
        column.metric(
            "Average ROM",
            "—" if session["average_rom"] is None else f"{session['average_rom']:.1f}°",
        )
        column.metric(
            "Average repetition duration",
            "—"
            if session["average_repetition_duration_seconds"] is None
            else f"{session['average_repetition_duration_seconds']:.2f} s",
        )

    st.subheader("Calculated differences (second − first)")
    changes = result["changes_second_minus_first"]
    difference_columns = st.columns(3)
    difference_columns[0].metric("Repetitions", changes["total_repetitions"])
    difference_columns[1].metric(
        "Average ROM",
        "—" if changes["average_rom"] is None else f"{changes['average_rom']:+.1f}°",
    )
    difference_columns[2].metric(
        "Average repetition duration",
        "—"
        if changes["average_repetition_duration_seconds"] is None
        else f"{changes['average_repetition_duration_seconds']:+.2f} s",
    )
    measured_pattern, difference_pattern = comparison_figures(result)
    if measured_pattern is not None:
        st.plotly_chart(measured_pattern, use_container_width=True)
    if difference_pattern is not None:
        st.plotly_chart(difference_pattern, use_container_width=True)
    elif changes["elbow_angle_pattern_by_phase_degrees"]:
        st.info("A phase-wise difference is unavailable where one session has no measurement for that phase.")

    st.subheader("Left/right summary · all assigned sessions for this athlete")
    st.caption("This summary covers the athlete's full history; the filters above control the two selectable sessions.")
    st.dataframe(
        [
            {"Arm": arm, **values}
            for arm, values in result["left_vs_right_arm"].items()
        ],
        use_container_width=True,
        hide_index=True,
    )


def _parse_optional_signed_float(value, field_name):
    value = value.strip()
    if not value:
        return None
    try:
        parsed = float(value)
    except ValueError as exc:
        raise ValueError(f"{field_name} must be a number or left blank.") from exc
    if not math.isfinite(parsed):
        raise ValueError(f"{field_name} must be finite.")
    return parsed



def _render_max30100_analysis(athlete_id, session_id):
    st.subheader("MAX30100 Physiological Monitoring")
    st.caption(
        "MAX30100 prototype estimates from the pulse-oximeter library. "
        "They are not medical-grade measurements."
    )
    try:
        analysis = get_session_max30100_analysis(athlete_id, session_id)
    except KeyError:
        st.info("MAX30100 history requires sql/migrations/20261223_create_max30100_sensor_data.sql.")
        return
    except Exception:
        logger.exception(
            "Could not load MAX30100 data for athlete_id=%s session_id=%s",
            athlete_id,
            session_id,
        )
        st.error("MAX30100 measurements could not be loaded. Check database access and migration status.")
        return
    if analysis is None:
        st.info("MAX30100 readings are unavailable for this athlete and session.")
        return
    if analysis["status"] == "empty":
        st.info("No MAX30100 samples are stored for this session.")
        return

    columns = st.columns(4)
    columns[0].metric(
        "Average heart rate",
        "Unavailable" if analysis["average_heart_rate_bpm"] is None
        else f"{analysis['average_heart_rate_bpm']:.1f} BPM",
    )
    columns[1].metric(
        "Average SpO₂",
        "Unavailable" if analysis["average_spo2_percent"] is None
        else f"{analysis['average_spo2_percent']:.1f}%",
    )
    columns[2].metric(
        "Minimum heart rate",
        "Unavailable" if analysis["minimum_heart_rate_bpm"] is None
        else f"{analysis['minimum_heart_rate_bpm']:.1f} BPM",
    )
    columns[3].metric(
        "Maximum heart rate",
        "Unavailable" if analysis["maximum_heart_rate_bpm"] is None
        else f"{analysis['maximum_heart_rate_bpm']:.1f} BPM",
    )
    count_columns = st.columns(3)
    count_columns[0].metric("Valid readings", analysis["valid_reading_count"])
    count_columns[1].metric("Invalid readings", analysis["invalid_reading_count"])
    count_columns[2].metric("Total readings", analysis["sample_count"])
    st.caption(
        f"Athlete {athlete_id} | Session {session_id} | "
        f"valid HR samples: {analysis['heart_rate_valid_count']} | "
        f"valid SpO2 samples: {analysis['spo2_valid_count']}"
    )
    chart_columns = st.columns(2)
    for column, measurement in zip(chart_columns, ("heart_rate_bpm", "spo2_percent")):
        figure = max30100_measurement_figure(
            analysis["time_series"], session_id=session_id, measurement=measurement
        )
        if figure is None:
            title = "heart-rate" if measurement == "heart_rate_bpm" else "SpO₂"
            column.info(f"No valid timestamped {title} values are available to chart.")
        else:
            column.plotly_chart(figure, use_container_width=True)

def _render_imu_workout_history(athlete_id, history, arm_filter):
    """Render raw movement measurements and persisted IMU rep summaries."""
    sessions = scoped_sessions(history, athlete_id)
    if not sessions:
        st.info("No sessions match the current athlete and workout filters.")
        return
    session_by_id = {row["session_id"]: row for row in sessions}

    st.subheader("IMU Movement Analysis")
    st.caption(
        "Raw IMU-derived movement measurements from accelerometer and gyroscope readings. "
        "These are not validated elbow angles, FQS/TDI, fatigue scores, or clinical assessments."
    )
    selected_id = st.selectbox(
        "Session for raw IMU movement analysis",
        options=list(session_by_id),
        format_func=lambda session_id: session_label(session_by_id[session_id]),
        key="imu_raw_movement_session_id",
    )
    if not valid_session_selection(history, athlete_id, selected_id):
        st.warning("That session is outside the selected athlete or current filters.")
    else:
        try:
            raw_analysis = get_session_imu_movement_analysis(athlete_id, selected_id)
        except Exception:
            logger.exception(
                "Could not load raw IMU movement data for athlete_id=%s session_id=%s",
                athlete_id,
                selected_id,
            )
            st.error("Raw IMU movement measurements could not be loaded. Check database access.")
            raw_analysis = None
        if raw_analysis is None:
            st.info("Raw IMU samples are unavailable for this athlete and session.")
        elif raw_analysis["status"] == "empty":
            st.info("No raw IMU samples are stored for this session.")
        elif raw_analysis["status"] == "no_valid_axes":
            st.info("Raw IMU rows exist, but no complete finite accelerometer or gyroscope axis sets are available.")
        else:
            st.caption(
                f"Athlete {athlete_id} · Session {selected_id} · "
                f"{raw_analysis['raw_sample_count']} raw samples · "
                f"{raw_analysis['ignored_sensor_rows']} unrecognized sensor rows ignored"
            )
            for sensor in ("bicep", "forearm"):
                metrics = raw_analysis["sensors"][sensor]
                st.markdown(f"**{sensor.title()} sensor**")
                columns = st.columns(4)
                metric_values = (
                    ("Average angular velocity", "average_angular_velocity_magnitude_dps", "deg/s"),
                    ("Peak angular velocity", "peak_angular_velocity_magnitude_dps", "deg/s"),
                    ("Average acceleration magnitude", "average_acceleration_magnitude_g", "g"),
                    ("Peak acceleration magnitude", "peak_acceleration_magnitude_g", "g"),
                )
                for column, (label, key, units) in zip(columns, metric_values):
                    value = metrics[key]
                    column.metric(label, "—" if value is None else f"{value:.3f} {units}")
                st.caption(
                    f"Samples: {metrics['total_samples']} · valid gyro: "
                    f"{metrics['valid_gyroscope_samples']} · invalid gyro: "
                    f"{metrics['invalid_gyroscope_samples']} · valid acceleration: "
                    f"{metrics['valid_acceleration_samples']} · invalid acceleration: "
                    f"{metrics['invalid_acceleration_samples']}"
                )

            figures = (
                (imu_gyroscope_axes_figure(raw_analysis["time_series"], session_id=selected_id),
                 "No timestamped gyroscope axes are available to chart."),
                (imu_magnitude_figure(
                    raw_analysis["time_series"], magnitude_column="angular_velocity_magnitude",
                    title="Angular velocity magnitude", units="deg/s", session_id=selected_id,
                ), "No valid timestamped angular velocity magnitudes are available to chart."),
                (imu_magnitude_figure(
                    raw_analysis["time_series"], magnitude_column="acceleration_magnitude",
                    title="Acceleration magnitude", units="g", session_id=selected_id,
                ), "No valid timestamped acceleration magnitudes are available to chart."),
            )
            for figure, empty_message in figures:
                if figure is None:
                    st.info(empty_message)
                else:
                    st.plotly_chart(figure, use_container_width=True)

    if valid_session_selection(history, athlete_id, selected_id):
        _render_max30100_analysis(athlete_id, selected_id)

    try:
        analytics = get_athlete_imu_workout_history(
            athlete_id,
            session_ids=list(session_by_id),
            arm=None if arm_filter == "All" else arm_filter,
        )
    except KeyError:
        st.info("IMU workout history requires the additive imu_repetition_records migration. Review sql/migrations before applying it.")
        return
    except Exception:
        logger.exception("Could not load IMU history for athlete_id=%s", athlete_id)
        st.error("IMU workout history could not be loaded. Check the database and migration status.")
        return

    repetitions = analytics["repetitions"]
    if not repetitions:
        st.info("No valid persisted IMU repetitions match the current athlete, arm, date, and exercise filters.")
        return
    st.subheader("IMU session summaries")
    st.dataframe(analytics["session_summaries"], use_container_width=True, hide_index=True)
    st.subheader("IMU repetitions")
    st.dataframe(
        [{
            "Athlete ID": row.get("athlete_id"),
            "Session": session_label(session_by_id[row["session_id"]]),
            "Session ID": row.get("session_id"),
            "Arm": row.get("arm"),
            "Rep": row.get("rep_number"),
            "Minimum (°)": row.get("minimum_angle_degrees"),
            "Maximum (°)": row.get("maximum_angle_degrees"),
            "Peak (°)": row.get("peak_angle_degrees"),
            "ROM (°)": row.get("rom_degrees"),
            "Concentric (s)": row.get("concentric_duration_seconds"),
            "Eccentric (s)": row.get("eccentric_duration_seconds"),
            "Total (s)": row.get("total_duration_seconds"),
            "Validity": row.get("measurement_status"),
            "Calibration": row.get("calibration_profile"),
            "Source": row.get("source_modality"),
            "Recorded at": row.get("recorded_at"),
        } for row in repetitions],
        use_container_width=True,
        hide_index=True,
    )


def _render_camera_imu_comparison(athlete_id, history):
    """Compare persisted reps only with valid angles and explicit clock mapping."""
    sessions = scoped_sessions(history, athlete_id)
    if not sessions:
        st.info("No sessions match the current filters.")
        return
    by_id = {row["session_id"]: row for row in sessions}
    selected_id = st.selectbox(
        "Workout session",
        options=list(by_id),
        format_func=lambda session_id: session_label(by_id[session_id]),
        key="camera_imu_session_id",
    )
    if not valid_session_selection(history, athlete_id, selected_id):
        st.warning("That session is outside the selected athlete or current filters.")
        return

    st.caption(f"Athlete {athlete_id} · Session {selected_id}")
    st.caption("Naive database timestamps need an explicit local UTC offset. Enter a measured IMU clock offset; enter 0 only if equivalence was verified.")
    with st.expander("Dual-Modal Biomechanical Consistency Index (DBCI) — experimental", expanded=True):
        st.write(
            "Proposed DBCI compares time-matched, neutral-relative camera and IMU elbow-angle samples. "
            "It requires explicit sensor alignment, a captured neutral pose, and a measured clock offset."
        )
        st.code("DBCI = 100 × max(0, 1 − MAE / τ)", language="text")
        st.caption(
            "MAE is the mean absolute difference in paired elbow angles. τ is a predeclared angular "
            "tolerance that must be selected and evaluated through physical validation; the dashboard "
            "does not supply a default."
        )
        st.info(
            "No DBCI is calculated for this session: the current database stores raw accelerometer and "
            "gyroscope readings, not a timestamped, aligned IMU elbow-angle series. Raw gyro magnitude "
            "is not treated as an elbow angle."
        )
    config_columns = st.columns(3)
    clock_text = config_columns[0].text_input(
        "Measured IMU clock offset (seconds added)", value="", key="camera_imu_offset"
    )
    utc_text = config_columns[1].text_input(
        "Local UTC offset for naive timestamps (minutes)", value="", key="camera_imu_utc_offset"
    )
    latency_text = config_columns[2].text_input(
        "Additional reader latency correction (seconds)", value="0", key="camera_imu_latency"
    )
    try:
        clock_offset = _parse_optional_signed_float(clock_text, "IMU clock offset")
        utc_offset = _parse_optional_signed_float(utc_text, "Local UTC offset")
        latency = _parse_optional_signed_float(latency_text, "Reader latency")
        if latency is None or latency < 0:
            raise ValueError("Reader latency must be zero or a positive number.")
    except ValueError as error:
        st.error(str(error))
        return
    tolerance = st.number_input(
        "Matching tolerance (seconds)", min_value=0.0, value=0.5, step=0.1,
        key="camera_imu_tolerance",
    )
    try:
        result = compare_persisted_session_repetitions(
            athlete_id,
            selected_id,
            imu_clock_offset_seconds=clock_offset,
            imu_latency_seconds=latency,
            tolerance_seconds=tolerance,
            naive_utc_offset_minutes=utc_offset,
        )
    except KeyError:
        st.info("IMU repetition storage is not available yet. Review and apply the additive migration in sql/migrations when ready.")
        return
    except Exception:
        logger.exception(
            "Camera/IMU comparison failed for athlete_id=%s session_id=%s",
            athlete_id,
            selected_id,
        )
        st.error("Camera/IMU comparison data could not be loaded. Check the database and migration status.")
        return
    if result is None:
        st.warning("This session is unavailable for the selected athlete.")
        return

    camera_rows = result.get("camera_repetitions", [])
    imu_rows = result.get("imu_repetitions", [])
    count_columns = st.columns(2)
    count_columns[0].metric("Camera repetitions", len(camera_rows))
    count_columns[1].metric("Stored valid IMU repetitions", len(imu_rows))
    if camera_rows:
        st.subheader("Camera repetition summaries")
        st.dataframe(
            [{
                "Rep": row.get("rep_number"),
                "ROM (°)": row.get("rom"),
                "Duration (s)": row.get("duration_seconds"),
                "Recorded at": row.get("recorded_at"),
            } for row in camera_rows],
            use_container_width=True,
            hide_index=True,
        )
    if imu_rows:
        st.subheader("IMU repetition summaries")
        st.dataframe(
            [{
                "Rep": row.get("rep_number"),
                "Arm": row.get("arm"),
                "ROM (°)": row.get("rom_degrees"),
                "Peak (°)": row.get("peak_angle_degrees"),
                "Concentric (s)": row.get("concentric_duration_seconds"),
                "Eccentric (s)": row.get("eccentric_duration_seconds"),
                "Total (s)": row.get("total_duration_seconds"),
                "Validity": row.get("measurement_status"),
                "Recorded at": row.get("recorded_at"),
            } for row in imu_rows],
            use_container_width=True,
            hide_index=True,
        )

    if result["status"] != "available":
        messages = {
            "unavailable_no_camera_repetitions": "No camera repetition records exist for this session.",
            "unavailable_no_imu_repetition_summaries": "No persisted IMU repetition summaries exist for this session.",
            "unavailable_invalid_imu_measurement": "An IMU summary is invalid or lacks the required preliminary validity label.",
            "unavailable_clock_offset_unconfigured": "Enter the measured IMU-to-camera clock offset before comparison.",
            "unavailable_timestamps_unusable": "A required repetition timestamp is missing or its timezone is not configured.",
        }
        st.info(messages.get(result["status"], result["status"]))
        return

    comparison = result["comparison"]
    st.subheader("Synchronization and agreement (descriptive)")
    metric_columns = st.columns(5)
    metric_columns[0].metric("Match status", comparison["status"])
    metric_columns[1].metric("Matched reps", comparison["matched_repetition_count"])
    matched_share = comparison["matched_repetition_percentage"]
    metric_columns[2].metric("Matched share", "—" if matched_share is None else f"{matched_share:.1f}%")
    rom_difference = comparison["mean_absolute_rom_difference_degrees"]
    metric_columns[3].metric(
        "Mean abs. ROM difference",
        "—" if rom_difference is None else f"{rom_difference:.1f}°",
    )
    duration_difference = comparison["mean_absolute_duration_difference_seconds"]
    metric_columns[4].metric(
        "Mean abs. duration difference",
        "—" if duration_difference is None else f"{duration_difference:.2f} s",
    )
    st.caption(
        f"Unmatched camera reps: {comparison['unmatched_camera_count']} · "
        f"unmatched IMU reps: {comparison['unmatched_imu_count']} · "
        f"count discrepancy (IMU − camera): {comparison['count_discrepancy_imu_minus_camera']}"
    )
    if comparison["matched_repetitions"]:
        st.dataframe(comparison["matched_repetitions"], use_container_width=True, hide_index=True)
    st.caption("Descriptive cross-modal differences only; neither modality is ground truth or clinically validated.")

def _live_session_label(row):
    state = "completed" if row.get("end_time") is not None else "open"
    return f"{session_label(row)} ({state})"


def _render_live_metrics(snapshot):
    st.subheader("Live workout metrics")
    columns = st.columns(6)
    columns[0].metric("Session status", snapshot["status"])
    count = snapshot.get("repetition_count")
    columns[1].metric("Repetitions", "—" if count is None else count)
    angle = snapshot.get("latest_elbow_angle")
    columns[2].metric("Latest elbow angle", "—" if angle is None else f"{angle:.1f}°")
    phase = snapshot.get("latest_movement_phase")
    columns[3].metric("Movement phase", phase or "—")
    stamp = snapshot.get("last_measurement_timestamp")
    columns[4].metric("Last measurement", str(stamp) if stamp is not None else "—")
    duration = snapshot.get("session_duration_seconds")
    if duration is None:
        duration_text = "—"
    else:
        minutes, seconds = divmod(int(duration), 60)
        duration_text = f"{minutes}m {seconds}s"
    columns[5].metric("Session duration", duration_text)


def _render_recent_workouts(snapshot):
    recent = snapshot.get("recent_workouts", [])
    with st.expander("Recent workouts", expanded=False):
        if not recent:
            st.info("No workout sessions are recorded for this athlete yet.")
            return
        for row in recent:
            if row.get("athlete_id") != snapshot["athlete_id"]:
                continue
            status = "Completed" if row.get("end_time") is not None else "Open"
            st.text(
                f"Session {row.get('session_id')} | {row.get('exercise_name') or 'Workout'} | "
                f"{row.get('selected_arm') or 'arm unavailable'} arm | "
                f"{row.get('start_time') or 'start time unavailable'} | {status}"
            )


@st.fragment(run_every=LIVE_REFRESH_SECONDS)
def _render_live_view(athletes):
    """Refresh only live monitoring; the analytics pages remain static between reruns."""
    if not athletes:
        st.info("No athlete profiles are available yet. Create one with the existing athlete CLI before capture.")
        return

    athlete_id = select_athlete_id(st, athletes, label="Athlete")
    if athlete_id is None:
        st.warning("Select an available athlete to continue.")
        return
    athlete = next(row for row in athletes if row["athlete_id"] == athlete_id)
    st.header(athlete["athlete_name"])

    st.caption(f"Live data is refreshed every {LIVE_REFRESH_SECONDS} seconds.")
    session_state_key = f"live_session_id_{athlete_id}"
    requested_session_id = st.session_state.get(session_state_key)
    try:
        snapshot = get_live_workout_snapshot(athlete_id, requested_session_id)
    except Exception:
        st.error("Live workout data could not be loaded. The panel will retry automatically.")
        return

    if not snapshot.get("valid_session", False):
        st.warning("The selected session is not owned by this athlete. Choose a valid session explicitly.")
        if st.button("Clear unavailable session selection", key=f"clear_live_session_{athlete_id}"):
            st.session_state.pop(session_state_key, None)
            st.rerun()
        return

    open_sessions = [
        row for row in snapshot.get("open_sessions", [])
        if row.get("athlete_id") == athlete_id and row.get("end_time") is None
    ]
    options_by_id = {row["session_id"]: row for row in open_sessions}
    current_session = snapshot.get("session")
    if current_session and current_session.get("athlete_id") == athlete_id:
        options_by_id[current_session["session_id"]] = current_session
    if requested_session_id is not None and requested_session_id not in options_by_id:
        options_by_id[requested_session_id] = {
            "session_id": requested_session_id,
            "athlete_id": athlete_id,
            "exercise_name": "Unavailable session",
            "end_time": None,
        }

    if options_by_id:
        options = list(options_by_id)
        if requested_session_id in options:
            index = options.index(requested_session_id)
        elif len(open_sessions) == 1:
            index = options.index(open_sessions[0]["session_id"])
        else:
            index = None
        selected_id = st.selectbox(
            "Workout session",
            options=options,
            index=index,
            placeholder="Select an open workout session",
            format_func=lambda key: _live_session_label(options_by_id[key]),
            key=session_state_key,
        )
        if selected_id is not None and selected_id != snapshot.get("session_id"):
            try:
                snapshot = get_live_workout_snapshot(athlete_id, selected_id)
            except Exception:
                st.error("Live workout data could not be loaded. The panel will retry automatically.")
                return
        if selected_id is None:
            st.info("Multiple open sessions exist. Select the session to monitor; the dashboard will not choose one automatically.")
            _render_recent_workouts(snapshot)
            return
        if not snapshot.get("valid_session", False):
            st.warning("This session is not available for the selected athlete. No session data is shown.")
            _render_recent_workouts(snapshot)
            return
    else:
        st.info("No Active Workout")
        snapshot = dict(snapshot)
        snapshot["status"] = "No Active Workout"
        snapshot["repetition_count"] = None
        _render_live_metrics(snapshot)
        st.info("Start a capture session for this athlete to see live measurements.")
        _render_recent_workouts(snapshot)
        return

    _render_live_metrics(snapshot)
    st.metric("IMU status", "Samples available" if snapshot["imu_available"] else "Unavailable")
    if snapshot["measurements"]:
        figure = angle_measurement_figure(
            snapshot["measurements"],
            angle_column="elbow_angle",
            title="Recent measured elbow angle",
            session_id=snapshot["session_id"],
        )
        if figure is not None:
            st.plotly_chart(figure, use_container_width=True)
        else:
            st.info("Waiting for an elbow-angle sample in this session.")
    else:
        st.info("Waiting for Measurements")
    _render_recent_workouts(snapshot)


@st.fragment(run_every=EMPTY_ROSTER_REFRESH_SECONDS)
def _render_empty_roster():
    """Recheck an empty athlete roster without forcing a browser refresh."""
    try:
        athletes = list_athletes(order_by="athlete_name")
    except Exception:
        st.error("Athlete profiles could not be loaded. The dashboard will retry automatically.")
        return
    if athletes:
        st.success("An athlete is now available. Reloading the dashboard selection.")
        st.rerun()
        return
    st.info("No athlete profiles are available yet. Create one with the existing athlete CLI, then start capture.")


def _parse_optional_int(value, field_name):
    value = value.strip()
    if not value:
        return None
    try:
        parsed = int(value)
    except ValueError as exc:
        raise ValueError(f"{field_name} must be a whole number or left blank.") from exc
    if parsed < 0:
        raise ValueError(f"{field_name} cannot be negative.")
    return parsed


def _parse_optional_float(value, field_name):
    value = value.strip()
    if not value:
        return None
    try:
        parsed = float(value)
    except ValueError as exc:
        raise ValueError(f"{field_name} must be a number or left blank.") from exc
    if not math.isfinite(parsed) or parsed <= 0:
        raise ValueError(f"{field_name} must be a finite number greater than zero.")
    return parsed


def _profile_value(value, suffix=""):
    return "Not provided" if value is None else f"{value}{suffix}"


def _athlete_profile_label(athlete):
    kind = "DEMO / TEST" if is_demo_athlete(athlete) else "ATHLETE"
    return f"{athlete['athlete_name']} · {kind} · ID {athlete['athlete_id']}"


def _render_athlete_management():
    """Manage athlete profiles using the existing athlete table and data service."""
    st.markdown(
        """
        <style>
        .athlete-management-hero {
            padding: 1.35rem 1.6rem;
            margin: 0.4rem 0 1.2rem 0;
            border: 1px solid rgba(54, 220, 190, 0.30);
            border-radius: 16px;
            background: linear-gradient(115deg, #101e2d 0%, #122c37 62%, #172a3f 100%);
            box-shadow: 0 12px 32px rgba(0, 0, 0, 0.22);
        }
        .athlete-management-kicker {
            color: #46dec2;
            font-size: 0.75rem;
            font-weight: 700;
            letter-spacing: 0.16em;
            text-transform: uppercase;
        }
        .athlete-management-title {
            color: #f3f7fb;
            font-size: 1.75rem;
            font-weight: 750;
            margin-top: 0.35rem;
        }
        .athlete-management-copy {
            color: #b2c2d1;
            margin-top: 0.25rem;
        }
        </style>
        <div class="athlete-management-hero">
          <div class="athlete-management-kicker">Athlete registry · profile controls</div>
          <div class="athlete-management-title">Athlete Management</div>
          <div class="athlete-management-copy">Keep each athlete's profile and workout history under its own athlete ID.</div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    flash = st.session_state.pop("athlete_management_flash", None)
    if flash:
        st.success(flash)

    register_col, profiles_col = st.columns([0.9, 1.3], gap="large")
    with register_col:
        st.subheader("Register athlete")
        st.caption("Full name is required. Leave unknown measurements blank; they will remain unprovided.")
        with st.form("register_athlete_form", clear_on_submit=True):
            new_name = st.text_input("Full name", max_chars=100)
            new_age = st.text_input("Age", placeholder="Optional whole number")
            new_height = st.text_input("Height (cm)", placeholder="Optional; for example 172.5")
            new_weight = st.text_input("Weight (kg)", placeholder="Optional; for example 68.2")
            register = st.form_submit_button("Register athlete", type="primary", use_container_width=True)
        if register:
            try:
                age = _parse_optional_int(new_age, "Age")
                height = _parse_optional_float(new_height, "Height")
                weight = _parse_optional_float(new_weight, "Weight")
                athlete_id = create_athlete(
                    new_name, age=age, height_cm=height, weight_kg=weight
                )[0]
            except DuplicateAthleteError as error:
                st.error(str(error))
            except ValueError as error:
                st.error(str(error))
            except Exception as error:
                logger.exception("Athlete registration failed")
                st.error(
                    "Athlete registration failed due to an unexpected "
                    f"{type(error).__name__}. Full details were logged in the terminal. "
                    "If this is a database error, verify the MySQL service and schema."
                )
            else:
                st.session_state[ATHLETE_SELECTION_KEY] = athlete_id
                st.session_state["management_profile_id"] = athlete_id
                st.session_state["athlete_management_flash"] = (
                    f"Athlete registered with athlete_id {athlete_id} and selected for the dashboard."
                )
                st.rerun()

    with profiles_col:
        st.subheader("Athlete profiles")
        try:
            athletes = list_athletes(order_by="athlete_name", limit=None)
        except Exception:
            st.error("Athlete profiles could not be loaded. Check the database connection and try again.")
            return
        if not athletes:
            st.info("No profiles are registered yet.")
            return

        st.caption(f"{len(athletes)} registered profiles. Demo / Test profiles are protected and remain available for testing.")
        for athlete in athletes:
            with st.container(border=True):
                name_col, age_col, height_col, weight_col = st.columns([1.7, 0.75, 0.95, 0.95])
                badge = "DEMO / TEST" if is_demo_athlete(athlete) else "REAL ATHLETE"
                name_col.markdown(f"**{athlete['athlete_name']}**")
                name_col.caption(f"{badge} · athlete_id {athlete['athlete_id']}")
                age_col.metric("Age", _profile_value(athlete.get("age")))
                height_col.metric("Height", _profile_value(athlete.get("height_cm"), " cm"))
                weight_col.metric("Weight", _profile_value(athlete.get("weight_kg"), " kg"))

        athletes_by_id = {row["athlete_id"]: row for row in athletes}
        profile_ids = list(athletes_by_id)
        preferred_id = st.session_state.get("management_profile_id")
        if preferred_id not in profile_ids:
            preferred_id = st.session_state.get(ATHLETE_SELECTION_KEY)
        selected_index = profile_ids.index(preferred_id) if preferred_id in profile_ids else 0
        selected_id = st.selectbox(
            "View or edit profile",
            options=profile_ids,
            index=selected_index,
            format_func=lambda value: _athlete_profile_label(athletes_by_id[value]),
            key="management_profile_id",
        )
        athlete = athletes_by_id[selected_id]
        st.markdown(f"#### {athlete['athlete_name']}")
        st.caption(
            f"athlete_id {selected_id} · "
            f"Age: {_profile_value(athlete.get('age'))} · "
            f"Height: {_profile_value(athlete.get('height_cm'), ' cm')} · "
            f"Weight: {_profile_value(athlete.get('weight_kg'), ' kg')}"
        )
        if st.button("Use this athlete in the dashboard", key="use_managed_athlete"):
            st.session_state[ATHLETE_SELECTION_KEY] = selected_id
            st.session_state["athlete_management_flash"] = (
                f"{athlete['athlete_name']} (athlete_id {selected_id}) is selected for dashboard analytics."
            )
            st.rerun()

        if is_demo_athlete(athlete):
            st.info("Demo Athlete profiles are read-only test records and cannot be renamed or edited here.")
        else:
            st.subheader("Edit athlete")
            with st.form(f"edit_athlete_form_{selected_id}"):
                edit_name = st.text_input(
                    "Full name", value=athlete.get("athlete_name") or "", max_chars=100
                )
                edit_age = st.text_input(
                    "Age", value="" if athlete.get("age") is None else str(athlete["age"]),
                    placeholder="Optional whole number",
                )
                edit_height = st.text_input(
                    "Height (cm)",
                    value="" if athlete.get("height_cm") is None else str(athlete["height_cm"]),
                    placeholder="Optional",
                )
                edit_weight = st.text_input(
                    "Weight (kg)",
                    value="" if athlete.get("weight_kg") is None else str(athlete["weight_kg"]),
                    placeholder="Optional",
                )
                save_profile = st.form_submit_button("Save profile changes", type="primary")
            if save_profile:
                try:
                    updated = update_athlete(
                        selected_id,
                        athlete_name=edit_name,
                        age=_parse_optional_int(edit_age, "Age"),
                        height_cm=_parse_optional_float(edit_height, "Height"),
                        weight_kg=_parse_optional_float(edit_weight, "Weight"),
                    )
                except (DuplicateAthleteError, ProtectedDemoAthleteError, ValueError) as error:
                    st.error(str(error))
                except Exception:
                    st.error("Athlete profile could not be updated. Check the database connection and try again.")
                else:
                    st.session_state["athlete_management_flash"] = (
                        f"Saved profile changes for athlete_id {selected_id}."
                        if updated else "No profile fields changed."
                    )
                    st.rerun()


def _render_biomechanical_intelligence(athlete_id, session_analytics):
    """Render on-demand heuristic results from already-fetched session records."""
    analysis = analyze_bicep_curl_records(
        athlete_id,
        session_analytics["session"],
        session_analytics["repetitions"],
        session_analytics["biomechanical_measurements"],
    )
    if analysis is None:
        st.info("Technique Analysis currently supports recorded Bicep Curl sessions only.")
        return

    st.subheader("Biomechanical Intelligence")
    st.caption(
        "FQS and TDI are transparent prototype calculations from stored measurements. "
        "They are not clinical standards, fatigue predictions, or machine-learning outputs."
    )
    with st.expander("Research index implementation status"):
        st.dataframe(
            [
                {"Index": "FQS", "Status": "Implemented prototype · camera-derived"},
                {"Index": "TDI", "Status": "Implemented prototype · camera FQS trend; not a fatigue measure"},
                {"Index": "FAS", "Status": "Implemented prototype · camera performance retention; not physiological fatigue"},
                {"Index": "PBS", "Status": "Implemented prototype · explicitly paired left/right sessions"},
                {"Index": "FTFP", "Status": "No validated prediction · experimental camera technique-risk indicator available"},
                {"Index": "DBCI", "Status": "Experimental method · current stored data cannot produce an angle agreement score"},
            ],
            use_container_width=True,
            hide_index=True,
        )
    fqs_col, tdi_col, coverage_col, reps_col = st.columns(4)
    fqs_value = analysis["fqs"]["average"]
    fqs_col.metric("Average repetition FQS", "Unavailable" if fqs_value is None else f"{fqs_value:.1f} / 100")
    tdi_value = analysis["tdi"]["session_tdi"]
    tdi_col.metric("Session TDI", "Insufficient data" if tdi_value is None else f"{tdi_value:.1f} / 100")
    coverage_col.metric("FQS data coverage", f"{analysis['data_quality']['fqs_coverage_percentage']:.0f}%")
    reps_col.metric("Scorable repetitions", f"{analysis['fqs']['scorable_repetitions']} / {analysis['repetition_count']}")

    tempo_cv = analysis["tempo"]["cv"]
    st.metric(
        "Session repetition-duration CV",
        "Unavailable" if tempo_cv is None else f"{tempo_cv * 100:.1f}%",
        help="One session-level coefficient of variation across valid repetition durations; it is not a per-repetition value.",
    )
    for issue in analysis.get("session_issues", []):
        st.warning(
            f"{issue['label']}: {issue['measured']:.3f} {issue['unit']} "
            f"(configured threshold {issue['threshold']:.3f}). This is a session-level result."
        )

    st.caption(f"FQS interpretation: {analysis['fqs']['interpretation']}")
    st.caption(f"Recorded technique classification: {analysis['classification']}")
    if analysis["tdi"]["status"] == "available":
        st.caption(
            f"TDI baseline: {analysis['tdi']['baseline_fqs']:.1f} FQS from repetitions "
            f"{analysis['tdi']['baseline_repetition_numbers']}; {analysis['tdi']['interpretation']}. "
            "TDI describes recorded technique change and does not establish fatigue."
        )
    else:
        st.info(analysis["tdi"]["reason"])

    st.markdown("**FQS component breakdown (calculated from measured values)**")
    component_columns = st.columns(3)
    for column, key, label in zip(
        component_columns,
        ("rom", "shoulder", "tempo"),
        ("ROM component", "Shoulder stability component", "Tempo component"),
    ):
        values = [
            row["components"][key]["score"] for row in analysis["repetitions"]
            if row["components"][key]["score"] is not None
        ]
        column.metric(label, "Unavailable" if not values else f"{sum(values) / len(values):.1f} / 100")

    fqs_chart, tdi_chart = repetition_score_figures(analysis["repetitions"])
    if fqs_chart is not None:
        st.plotly_chart(fqs_chart, use_container_width=True)
    else:
        st.info("FQS cannot be scored from the available repetition records.")
    if tdi_chart is not None:
        st.plotly_chart(tdi_chart, use_container_width=True)
    else:
        st.info("TDI by repetition is unavailable until three baseline and later scorable repetitions exist.")

    shoulder_chart = shoulder_excursion_figure(analysis["repetitions"])
    if shoulder_chart is not None:
        st.plotly_chart(shoulder_chart, use_container_width=True)
    else:
        st.info("Shoulder excursion is unavailable without three associated shoulder samples per repetition.")
    issues_chart = technique_issue_figure(analysis["issue_summary"])
    if issues_chart is not None:
        st.plotly_chart(issues_chart, use_container_width=True)
        for issue in analysis["issue_summary"].values():
            evidence = "; ".join(
                f"rep {sample['rep_number']}: {sample['measured']} {sample['unit']} "
                f"(threshold {sample['threshold']})"
                for sample in issue["examples"]
            )
            st.caption(f"{issue['label']} — {issue['count']} repetition(s). {evidence}")
    elif analysis["repetition_count"]:
        st.info("No configured technique issue was detected in the available measurements.")

    with st.expander("Repetition results and data quality", expanded=False):
        st.caption(
            "Analyzed durations use stored movement-phase timestamps where available; "
            "the original stored duration is shown separately."
        )
        rows = []
        for repetition in analysis["repetitions"]:
            components = repetition["components"]
            rows.append({
                "Rep": repetition["rep_number"],
                "FQS": repetition["fqs"],
                "FQS interpretation": repetition["interpretation"],
                "TDI": repetition["tdi"],
                "Measured ROM (°)": components["rom"]["measured_rom_degrees"],
                "ROM score": components["rom"]["score"],
                "Shoulder excursion (°)": components["shoulder"]["excursion_degrees"],
                "Shoulder samples": repetition["shoulder_association"]["valid_sample_count"],
                "Shoulder association": repetition["shoulder_association"]["quality"],
                "Analyzed duration (s)": repetition["duration_seconds"],
                "Analyzed duration source": repetition["duration_source"],
                "Original stored duration (s)": repetition["stored_duration_seconds"],
                "Tempo score": components["tempo"]["score"],
                "Classification": repetition["classification"],
                "Issues": ", ".join(issue["label"] for issue in repetition["issues"]),
            })
        if rows:
            st.dataframe(rows, use_container_width=True, hide_index=True)
        st.write({
            "repetitions analyzed": analysis["tdi"]["repetitions_analyzed"],
            "repetitions excluded": analysis["tdi"]["repetitions_excluded"],
            "TDI data coverage": f"{analysis['tdi']['data_coverage'] * 100:.1f}%",
            "measurement association": analysis["data_quality"]["measurement_to_repetition_association"],
            "duration calculation": analysis["data_quality"]["duration_reconstruction_note"],
            "reliability": analysis["data_quality"]["reliability_note"],
        })


def _render_technique_analysis_page(athlete_id, history):
    sessions = scoped_sessions(history, athlete_id)
    if not sessions:
        st.info("No Bicep Curl sessions match the selected athlete and current filters.")
        return
    by_id = {row["session_id"]: row for row in sessions}
    selected_id = st.selectbox(
        "Workout session for technique analysis",
        options=list(by_id),
        format_func=lambda session_id: session_label(by_id[session_id]),
        key="technique_analysis_session_id",
    )
    if not valid_session_selection(history, athlete_id, selected_id):
        st.warning("Choose a session belonging to the selected athlete and current filters.")
        return
    try:
        data = get_session_analytics(athlete_id, selected_id)
    except Exception:
        st.error("Session measurements could not be loaded for technique analysis.")
        return
    if data is None:
        st.warning("That session is unavailable for the selected athlete.")
        return
    st.header(f"Technique Analysis · Session {selected_id}")
    _render_biomechanical_intelligence(athlete_id, data)


def _render_fatigue_adaptation_page(athlete_id, history):
    """Render descriptive within-session camera performance retention."""
    sessions = [
        row for row in scoped_sessions(history, athlete_id)
        if (row.get("exercise_name") or "").strip().casefold() == "bicep curl"
    ]
    st.header("Fatigue Adaptation Score (FAS)")
    st.caption(
        "FAS is presented here as a within-session performance-retention index. "
        "It does not measure physiological fatigue or prove an adaptation."
    )
    with st.expander("Formula, assumptions, and limitations", expanded=True):
        st.markdown(
            "The camera-only score compares the first three and last three repetitions "
            "of one session. It averages available deterioration penalties and maps them "
            "to `100 × (1 − mean(penalties))`. The score is reported only with at least "
            "six repetitions, valid duration and ROM coverage in both windows, and at "
            "least one additional valid component."
        )
        st.markdown(
            "Duration slowdown is normalized so a 50% increase reaches penalty 1; ROM "
            "and FQS drops use proportional or 0–100 scaling; ROM consistency compares "
            "coefficients of variation with a 0.25 engineering scale; movement consistency "
            "uses changes in phase-proportion dispersion. These scales are transparent "
            "engineering choices, not validated physiological thresholds."
        )
        st.caption(
            "A lower score means more measured performance change in the selected session. "
            "Possible causes include pacing, effort, rest, measurement error, or fatigue; "
            "the available records cannot distinguish them. No clinical or fatigue diagnosis is made."
        )
    if not sessions:
        st.info("No Bicep Curl sessions match the selected athlete and current filters.")
        return
    by_id = {row["session_id"]: row for row in sessions}
    selected_id = st.selectbox(
        "Workout session for FAS",
        options=list(by_id),
        format_func=lambda session_id: session_label(by_id[session_id]),
        key="fas_session_id",
    )
    if not valid_session_selection(history, athlete_id, selected_id):
        st.warning("Choose a session belonging to the selected athlete and current filters.")
        return
    if selected_id not in by_id:
        st.warning("Choose a Bicep Curl session from the selected athlete's filtered history.")
        return
    try:
        result = get_session_fas(athlete_id, selected_id)
    except Exception:
        logger.exception("FAS calculation failed for athlete_id=%s session_id=%s", athlete_id, selected_id)
        st.error("FAS could not be calculated from this session's stored measurements.")
        return
    if result is None:
        st.warning("This session is unavailable for the selected athlete or is not a Bicep Curl session.")
        return
    if result["score"] is None:
        st.info(result.get("reason") or "This session does not have enough valid data for FAS.")
    else:
        st.metric("Camera-only performance retention", f"{result['score']:.1f} / 100")
        st.caption(
            f"Session {selected_id} · {result['selected_arm'] or 'arm unavailable'} arm · "
            f"{result['repetition_count']} repetitions · early reps "
            f"{result['early_window_rep_numbers']} · late reps {result['late_window_rep_numbers']}"
        )
        duration_records = result.get("duration_provenance", {}).get("repetitions", [])
        if duration_records:
            with st.expander("Analyzed and original stored durations", expanded=False):
                st.dataframe(
                    [{
                        "Repetition": row.get("rep_number"),
                        "Analyzed duration (s)": row.get("analyzed_duration_seconds"),
                        "Original stored duration (s)": row.get("stored_duration_seconds"),
                        "Source": row.get("source"),
                    } for row in duration_records],
                    use_container_width=True,
                    hide_index=True,
                )
        figure = fas_component_figure(result)
        if figure is not None:
            st.plotly_chart(figure, use_container_width=True)
        st.subheader("Measured early/late values and calculated penalties")
        st.write({
            name.replace("_", " ").title(): {
                key: value for key, value in values.items() if key != "normalization"
            }
            for name, values in result["components"].items()
        })
        st.caption("Penalty 0 = no measured deterioration in that component; penalty 1 = capped maximum.")
    st.caption(_duration_source_caption(result.get("duration_provenance")))
    if result.get("duration_analysis_note"):
        st.caption(result["duration_analysis_note"])
    if result.get("excluded_components"):
        st.subheader("Unavailable components")
        for reason in result["excluded_components"]:
            st.caption(reason)
    if result.get("imu_raw_available") or any((result.get("imu_raw_sensor_positions_available") or {}).values()):
        st.info("Raw IMU data exists for this session, but it is excluded from FAS because camera/IMU time alignment and comparable calibration are not verified.")
    else:
        st.caption("No raw IMU samples were found for this session; FAS is camera-only.")
    st.caption("Observed performance deterioration is not synonymous with physiological fatigue.")


def _render_technique_risk_page(athlete_id, history):
    """Show experimental recent-pattern risk signals without claiming prediction."""
    sessions = [
        row for row in scoped_sessions(history, athlete_id)
        if (row.get("exercise_name") or "").strip().casefold() == "bicep curl"
    ]
    st.header("Experimental Technique Risk Indicator")
    st.warning(
        "This is not FTFP and does not predict that a technique failure will occur. "
        "The database contains no labeled failure outcomes, so a prediction model "
        "cannot be trained or validated from the available records."
    )
    st.markdown(
        "The experimental 0–100 indicator compares the preceding three repetitions "
        "with the most recent three. It averages available penalties for FQS decline, "
        "ROM reduction, increased repetition-duration coefficient of variation, and "
        "increased movement-phase dispersion. ROM reduction and duration variation "
        "plus at least one other valid factor are required. The value is a descriptive "
        "pattern index, **not a failure probability or a fatigue score**."
    )
    st.caption(
        "Penalties use 0–1 clipping; duration CV increase is normalized by an "
        "engineering scale of 0.25. Equal weighting and all thresholds require "
        "prospective validation. FQS is the existing camera prototype calculation."
    )
    if not sessions:
        st.info("No Bicep Curl sessions match the selected athlete and current filters.")
        return
    by_id = {row["session_id"]: row for row in sessions}
    selected_id = st.selectbox(
        "Workout session for technique-pattern analysis",
        options=list(by_id),
        format_func=lambda session_id: session_label(by_id[session_id]),
        key="technique_risk_session_id",
    )
    if not valid_session_selection(history, athlete_id, selected_id) or selected_id not in by_id:
        st.warning("Choose a session belonging to the selected athlete and current filters.")
        return
    try:
        result = get_session_technique_risk(athlete_id, selected_id)
    except Exception:
        logger.exception(
            "Experimental technique-risk calculation failed for athlete_id=%s session_id=%s",
            athlete_id,
            selected_id,
        )
        st.error("The experimental indicator could not be calculated from this session.")
        return
    if result is None:
        st.warning("This session is unavailable for the selected athlete or is not a Bicep Curl session.")
        return
    if result["score"] is None:
        st.info(result.get("reason") or "This session has insufficient recent camera measurements.")
    else:
        st.metric("Experimental pattern index · not probability", f"{result['score']:.1f} / 100")
        st.caption(
            f"Session {selected_id} · {result['selected_arm'] or 'arm unavailable'} arm · "
            f"comparison: prior reps {result['prior_rep_numbers']} vs recent reps {result['recent_rep_numbers']}"
        )
        st.caption(_duration_source_caption(result.get("duration_provenance")))
        if result.get("duration_analysis_note"):
            st.caption(result["duration_analysis_note"])
        figure = technique_risk_trend_figure(result)
        if figure is not None:
            st.plotly_chart(figure, use_container_width=True)
        st.subheader("Contributing measured factors")
        if result["factors"]:
            st.write({
                name.replace("_", " ").title(): {
                    "normalized penalty": values["value"],
                    **{key: value for key, value in values.items() if key != "value"},
                }
                for name, values in result["factors"].items()
            })
        else:
            st.info("No component has sufficient valid data in both comparison windows.")
    if result.get("score") is None:
        st.caption(_duration_source_caption(result.get("duration_provenance")))
        if result.get("duration_analysis_note"):
            st.caption(result["duration_analysis_note"])
    if result.get("trend"):
        st.caption("Each trend point compares two adjacent three-repetition windows; it is descriptive only.")
    st.info(result["imu_exclusion_reason"])
    st.caption(
        "Observed technique-pattern changes can reflect pacing, voluntary effort, "
        "measurement quality, or other factors. No physiological fatigue or future "
        "failure claim is made."
    )


def _render_experimental_dbci_page(athlete_id, history):
    """Render read-only calibrated and synchronized camera/IMU comparisons."""
    st.header("Experimental Camera–IMU DBCI")
    st.warning(
        "Research prototype only. DBCI is a descriptive agreement index, not an accuracy "
        "percentage, clinical score, or proof that either modality is ground truth. "
        "Physical alignment and reference-instrument validation are still required."
    )
    st.markdown(
        "Only MediaPipe world-landmark 3D camera included angles are eligible; the existing 2D "
        "image-space angle is shown as a different measurement definition and is not compared. "
        "A fresh stationary calibration, measured sensor alignment and hinge axis, neutral pose, "
        "externally documented acquisition-latency correction and uncertainty bound, and a "
        "predeclared documented τ are required. Host receipt-time residuals alone do not establish "
        "physical synchronization. DBCI = `100 × max(0, 1 − MAE / τ)`."
    )
    sessions = [
        row for row in scoped_sessions(history, athlete_id)
        if (row.get("exercise_name") or "").strip().casefold() == "bicep curl"
    ]
    if not sessions:
        st.info("No Bicep Curl sessions match the selected athlete and current filters.")
        return
    by_id = {row["session_id"]: row for row in sessions}
    selected_id = st.selectbox(
        "Workout session for camera–IMU analysis",
        options=list(by_id),
        format_func=lambda session_id: session_label(by_id[session_id]),
        key="experimental_dbci_session_id",
    )
    if not valid_session_selection(history, athlete_id, selected_id) or selected_id not in by_id:
        st.warning("Choose a session belonging to the selected athlete and current filters.")
        return
    try:
        result = get_camera_imu_experiment(athlete_id, selected_id)
    except Exception:
        logger.exception("Camera–IMU experiment retrieval failed for athlete_id=%s session_id=%s", athlete_id, selected_id)
        st.error("Camera–IMU experiment artifacts could not be read for this session.")
        return
    if result is None:
        st.warning("This session is unavailable for the selected athlete.")
        return
    st.caption(f"Athlete {athlete_id} · Session {selected_id} · {result.get('selected_arm') or 'arm unavailable'} arm")

    calibration = result.get("imu_calibration")
    if calibration:
        st.subheader("Fresh IMU calibration and alignment")
        st.write({
            "Calibration status": calibration.get("status"),
            "Stationary window (seconds)": calibration.get("duration_seconds"),
            "Selected arm": calibration.get("selected_arm"),
            "Placement": calibration.get("sensor_placement"),
            "Physical alignment self-attested": calibration.get("physical_alignment_confirmed"),
            "Alignment method": calibration.get("physical_alignment_method"),
            "Neutral reference captured": calibration.get("neutral_reference_captured"),
            "Flexion sign": calibration.get("flexion_sign"),
            "Alignment": calibration.get("alignment_config"),
            "Hinge axis configuration": calibration.get("hinge_axis_config"),
            "Predeclared DBCI tolerance (degrees)": calibration.get("dbci_tolerance_degrees"),
            "Tolerance source": calibration.get("dbci_tolerance_source"),
            "Acquisition synchronization validation": calibration.get("synchronization_validation"),
        })
        for position, info in calibration.get("sensor_estimates", {}).items():
            st.write({
                position.title(): {
                    "I2C address": info.get("i2c_address"),
                    "placement": info.get("sensor_placement"),
                    "stationary gyro bias (deg/s)": info.get("gyro_bias_dps"),
                    "gyro axis standard deviation (deg/s)": info.get("gyro_axis_std_dps"),
                    "acceleration norm mean (g)": info.get("accel_norm_mean_g"),
                    "acceleration norm standard deviation (g)": info.get("accel_norm_std_g"),
                    "quality": calibration.get("quality"),
                }
            })
    else:
        st.info("No accepted per-session calibration artifact exists. Existing right-arm gyro offsets alone do not establish mounting or neutral orientation.")

    synchronization = result.get("synchronization")
    if synchronization:
        st.subheader("Clock synchronization quality")
        st.write({
            "Status": synchronization.get("status"),
            "Classification": synchronization.get("synchronization_classification", "estimated"),
            "Method": synchronization.get("method"),
            "Estimated host-minus-device offset (s)": synchronization.get("estimated_host_minus_device_offset_seconds"),
            "Clock drift (ppm)": synchronization.get("drift_ppm"),
            "Receipt residual p50 (s; not acquisition uncertainty)": synchronization.get("receipt_residual_p50_seconds"),
            "Receipt residual p95 (s; not acquisition uncertainty)": synchronization.get("receipt_residual_p95_seconds"),
            "Maximum receipt residual (s)": synchronization.get("receipt_residual_max_seconds"),
            "I2C read-completion skew p95 (ms)": synchronization.get("i2c_read_completion_skew_p95_ms"),
            "I2C read-completion skew max (ms)": synchronization.get("i2c_read_completion_skew_max_ms"),
            "Read-skew caveat": synchronization.get("i2c_read_skew_interpretation"),
            "Clock observations": synchronization.get("observation_count"),
            "Paired sensor ticks": synchronization.get("paired_device_ticks"),
            "Receipt skew p95 (s)": synchronization.get("pair_receipt_skew_p95_seconds"),
            "Interpretation": synchronization.get("interpretation"),
        })
    else:
        st.info("No synchronization fit is available.")

    neutral = result.get("camera_neutral_reference")
    if neutral:
        st.write({"Camera neutral reference": neutral})
    if result.get("matched_sample_count", 0):
        stats = st.columns(4)
        stats[0].metric("Matched samples", result["matched_sample_count"])
        stats[1].metric("Camera coverage", f"{result['matched_camera_coverage']:.1%}")
        mae = result.get("mean_absolute_difference_degrees")
        rmse = result.get("root_mean_square_difference_degrees")
        stats[2].metric("MAE (degrees)", "—" if mae is None else f"{mae:.2f}")
        stats[3].metric("RMSE (degrees)", "—" if rmse is None else f"{rmse:.2f}")
        st.write({"Correlation": result.get("correlation"), "Resampling": result.get("interpolation")})
        st.caption(
            f"Angle sources: {result.get('camera_angle_source')} compared with "
            f"{result.get('imu_angle_source')}; both mapped to {result.get('common_comparison_convention')}. "
            f"Timing classification: {result.get('synchronization_classification')}."
        )
        for figure in (
            camera_imu_angle_figure(result),
            camera_imu_difference_figure(result),
        ):
            if figure is not None:
                st.plotly_chart(figure, use_container_width=True)
    else:
        st.info(f"Angle comparison unavailable: {result.get('reason', result.get('status'))}.")

    if result.get("dbci") is not None:
        st.metric("Experimental DBCI", f"{result['dbci']:.1f} / 100")
        st.caption(
            f"Calculated using predeclared τ = {result['dbci_tau_degrees']:.3g}° "
            f"({result.get('dbci_tau_source')}). This is a normalized agreement index, "
            "not an accuracy percentage."
        )
    elif result.get("mean_absolute_difference_degrees") is not None:
        st.info("MAE and RMSE are available, but DBCI is withheld until you explicitly supply an experimental τ.")
    else:
        st.caption(f"DBCI unavailable: {result.get('reason', result.get('status'))}.")
    st.caption(
        "Six-axis IMUs have yaw drift and cannot observe absolute heading. Camera angles are 2D projections; "
        "sensor alignment, neutral pose, timing residuals, interpolation and off-axis motion limit comparison. "
        "No physical reference validation is represented by this prototype."
    )


def _render_digital_twin(athlete_id):
    try:
        twin = get_athlete_digital_twin(athlete_id)
    except Exception:
        st.error("The athlete movement profile could not be calculated from stored records.")
        return
    if twin is None:
        st.warning("This athlete profile is unavailable.")
        return
    athlete = twin["athlete"]
    st.header("Athlete Digital Twin Profile")
    st.caption(f"Athlete ID {athlete_id} · {athlete['athlete_name']}")
    if twin["status"] == "demo_profile_excluded":
        st.info(twin["reason"])
        return
    st.write({
        "Age": _profile_value(athlete.get("age")),
        "Height (cm)": _profile_value(athlete.get("height_cm")),
        "Weight (kg)": _profile_value(athlete.get("weight_kg")),
    })
    if twin["status"] == "insufficient_history":
        st.info("No stored Bicep Curl history is available to establish a movement profile yet.")

    signature = twin["movement_signature"]
    st.subheader("Measured movement signature and derived baseline")
    st.caption(
        "Measured aggregates describe stored repetitions. A historical FQS baseline is shown only "
        "when at least three scorable repetitions exist."
    )
    columns = st.columns(6)
    rom = signature["typical_elbow_rom_degrees"]
    shoulder = signature["typical_shoulder_excursion_degrees"]
    columns[0].metric("Typical elbow ROM", "Unavailable" if rom["average"] is None else f"{rom['average']:.1f}°")
    columns[1].metric("Typical shoulder excursion", "Unavailable" if shoulder["average"] is None else f"{shoulder['average']:.1f}°")
    duration = signature["average_repetition_duration_seconds"]
    columns[2].metric("Average rep duration", "Unavailable" if duration is None else f"{duration:.2f} s")
    duration_cv = signature["repetition_duration_cv"]
    columns[3].metric("Rep duration CV", "Unavailable" if duration_cv is None else f"{duration_cv * 100:.1f}%")
    fqs_baseline = signature["historical_fqs_baseline"]
    columns[4].metric("Historical FQS baseline", "Insufficient data" if fqs_baseline is None else f"{fqs_baseline:.1f}")
    tdi = twin["latest_session_tdi"]
    columns[5].metric("Latest session TDI", "Insufficient data" if tdi is None else f"{tdi:.1f}")
    if signature["status"] != "baseline_established":
        st.info(f"Insufficient history for a personalized baseline ({signature['historical_fqs_sample_count']} scorable repetitions).")

    trends = twin["historical_development"]["session_trends"]
    rom_chart = athlete_trend_figure(
        trends, metric="average_rom", title="Recorded ROM by workout", y_axis_title="Average ROM (degrees)"
    )
    fqs_chart = athlete_trend_figure(
        trends, metric="average_fqs", title="Calculated FQS by workout", y_axis_title="Average FQS (0–100)"
    )
    duration_chart = athlete_trend_figure(
        trends, metric="average_duration_seconds", title="Recorded repetition duration by workout", y_axis_title="Average duration (seconds)"
    )
    for chart in (rom_chart, fqs_chart, duration_chart):
        if chart is not None:
            st.plotly_chart(chart, use_container_width=True)
    if not trends:
        st.info("Historical ROM, duration, FQS, and TDI trends will appear after stored Bicep Curl sessions are available.")
    st.subheader("Left/right performance from stored sessions")
    arm_comparison = twin["historical_development"]["left_right_comparison"]
    st.caption(arm_comparison["interpretation"])
    st.dataframe(
        [
            {"Arm": arm, **arm_comparison[arm]}
            for arm in ("left", "right")
        ],
        use_container_width=True,
        hide_index=True,
    )
    st.subheader("Historical development · latest minus earliest")
    st.write(twin["historical_development"]["first_to_latest_changes"])
    st.subheader("Latest session compared with prior-session baseline")
    st.dataframe(
        [
            {"Measure": label, **values}
            for key, label in (
                ("average_rom", "Average ROM (degrees)"),
                ("average_duration_seconds", "Average repetition duration (seconds)"),
                ("average_fqs", "Average FQS"),
                ("tdi", "Session TDI"),
            )
            for values in [twin["historical_development"]["latest_vs_prior_sessions"][key]]
        ],
        use_container_width=True,
        hide_index=True,
    )
    st.caption("These are calculated differences between stored sessions, not diagnoses or automatic fatigue classifications.")
    st.caption(signature["data_note"])


def _render_performance_balance_page(athlete_id, history):
    """Render a read-only, explicitly paired left/right PBS comparison."""
    st.header("Performance Balance Score")
    st.caption(
        "PBS measures left/right parity across explicitly selected Bicep Curl sessions. "
        "It does not indicate which arm is better, diagnose an issue, or infer fatigue."
    )
    sessions = [
        row for row in scoped_sessions(history, athlete_id)
        if (row.get("exercise_name") or "").strip().casefold() == "bicep curl"
    ]
    left_sessions = [row for row in sessions if row.get("selected_arm") == "left"]
    right_sessions = [row for row in sessions if row.get("selected_arm") == "right"]
    if not left_sessions or not right_sessions:
        st.info("The selected athlete and current filters need at least one left-arm and one right-arm Bicep Curl session.")
        return

    left_by_id = {row["session_id"]: row for row in left_sessions}
    right_by_id = {row["session_id"]: row for row in right_sessions}
    left_column, right_column = st.columns(2)
    left_id = left_column.selectbox(
        "Left-arm session",
        options=list(left_by_id),
        format_func=lambda value: session_label(left_by_id[value]),
        key="pbs_left_session_id",
    )
    right_id = right_column.selectbox(
        "Right-arm session",
        options=list(right_by_id),
        format_func=lambda value: session_label(right_by_id[value]),
        key="pbs_right_session_id",
    )
    if not valid_session_selection(history, athlete_id, left_id) or not valid_session_selection(
        history, athlete_id, right_id
    ):
        st.warning("A selected session is outside the selected athlete or current workout filters.")
        return

    left_session = left_by_id[left_id]
    right_session = right_by_id[right_id]
    st.caption(
        f"Left session {left_id}: {left_session.get('start_time')} · "
        f"Right session {right_id}: {right_session.get('start_time')}. "
        "Session time proximity is shown as context only; it cannot prove the sessions are comparable."
    )
    try:
        left_features = get_pbs_session_features(athlete_id, left_id)
        right_features = get_pbs_session_features(athlete_id, right_id)
    except Exception:
        logger.exception(
            "PBS session feature retrieval failed for athlete_id=%s left=%s right=%s",
            athlete_id,
            left_id,
            right_id,
        )
        st.error("Session performance data could not be loaded. Check database access.")
        return
    if left_features is None or right_features is None:
        st.warning("Both sessions must be available Bicep Curl sessions owned by this athlete, with opposite arms selected.")
        return

    with st.expander("Selected session measurements", expanded=True):
        for label, features in (("Left", left_features), ("Right", right_features)):
            st.markdown(f"**{label} · Session {features['session_id']}**")
            columns = st.columns(6)
            columns[0].metric("Completed reps", features["repetition_count"])
            columns[1].metric(
                "Mean ROM",
                "Unavailable" if features["average_rom_degrees"] is None
                else f"{features['average_rom_degrees']:.1f}°",
            )
            columns[2].metric(
                "Mean FQS",
                "Unavailable" if features["average_fqs"] is None
                else f"{features['average_fqs']:.1f} / 100",
            )
            columns[3].metric(
                "Analyzed mean rep duration",
                "Unavailable" if features["average_repetition_duration_seconds"] is None
                else f"{features['average_repetition_duration_seconds']:.2f} s",
            )
            columns[4].metric(
                "Original stored mean duration",
                "Unavailable" if features.get("stored_average_repetition_duration_seconds") is None
                else f"{features['stored_average_repetition_duration_seconds']:.2f} s",
            )
            positions = features["imu_raw_sensor_positions_available"]
            available_positions = [name for name, available in positions.items() if available]
            columns[5].metric("Raw IMU sensors", ", ".join(available_positions) if available_positions else "None")
            st.caption(
                f"ROM coverage {features['rom_coverage']:.0%} · FQS coverage "
                f"{features['fqs_coverage']:.0%} · duration coverage {features['duration_coverage']:.0%}"
            )
            st.caption(_duration_source_caption(features.get("duration_provenance")))
            if features.get("duration_analysis_note"):
                st.caption(features["duration_analysis_note"])

    context_confirmed = st.checkbox(
        "I confirm these sessions represent comparable workouts (same exercise and testing protocol).",
        value=False,
        key="pbs_comparison_context_confirmed",
    )
    st.caption(
        "IMU angular-velocity features are included only when both sessions have comparable sensor "
        "calibration and verified time alignment. Raw angular velocity is not an elbow angle. The "
        "current records do not provide a left-arm bias profile, so raw IMU values are not included in PBS."
    )
    result = calculate_pbs(
        left_features,
        right_features,
        comparison_context_confirmed=context_confirmed,
    )
    if result["score"] is None:
        if result["status"] == "comparison_context_unconfirmed":
            st.info("Confirm that these are comparable workouts before calculating a PBS.")
        else:
            for reason in result["excluded_components"]:
                st.info(reason)
        return

    score_basis = "Camera + IMU" if result["score_basis"] == "camera_and_imu_equal_modality_weight" else "Camera only"
    metric_columns = st.columns(3)
    metric_columns[0].metric("PBS", f"{result['score']:.1f} / 100")
    metric_columns[1].metric("Score basis", score_basis)
    metric_columns[2].metric("Camera balance", f"{result['camera_balance_score']:.1f} / 100")
    figure = pbs_component_figure(result)
    if figure is not None:
        st.plotly_chart(figure, use_container_width=True)
    st.dataframe(
        [{
            "Component": key.replace("_", " ").title(),
            "Left value": component["left_value"],
            "Right value": component["right_value"],
            "Parity (0–100)": component["balance_score"],
            "Normalization": component["normalization"],
        } for key, component in result["camera_components"].items()],
        use_container_width=True,
        hide_index=True,
    )
    st.caption(
        "Camera parity is the mean of included ROM, FQS and duration parity components. "
        "Equal duration means similar tempo, not better performance."
    )
    if result["excluded_components"]:
        st.caption("Not included: " + "; ".join(result["excluded_components"]))


def main():
    st.set_page_config(page_title="Athlete Workout Analytics", layout="wide")
    st.title("AI Biomechanical Digital Twin")
    st.caption("Read-only athlete workout analytics")

    page = st.sidebar.radio(
        "Dashboard view",
        [
            "Athlete overview",
            "Workout history",
            "Session details",
            "Technique Analysis",
            "Digital Twin Profile",
            "Performance comparison",
            "Performance Balance Score",
            "Fatigue Adaptation Score",
            "Experimental Technique Risk Indicator",
            "IMU Workout History",
            "Camera vs IMU Comparison",
            "Experimental Camera–IMU DBCI",
            "Live Workout",
            "Athlete Management",
        ],
        key="dashboard_view",
    )

    if page == "Athlete Management":
        _render_athlete_management()
        return

    if page == "Live Workout":
        try:
            athletes = list_athletes(order_by="athlete_name")
        except Exception:
            st.error("Athlete profiles could not be loaded. Check the database connection and try again.")
            return
        if not athletes:
            _render_empty_roster()
        else:
            _render_live_view(athletes)
        return

    try:
        athletes = list_athletes(order_by="athlete_name")
    except Exception:
        st.error("Athlete profiles could not be loaded. Check the database connection and try again.")
        return
    if not athletes:
        st.info("No athlete profiles are available yet.")
        return

    athlete_id = select_athlete_id(st, athletes, label="Athlete", container=st.sidebar)
    if athlete_id is None:
        st.info("Choose an athlete to view workout analytics.")
        return
    athlete = next(
        (row for row in athletes if row["athlete_id"] == athlete_id),
        None,
    )
    if athlete is None:
        st.warning("Select a valid athlete to continue.")
        return

    st.sidebar.header("Workout filters")
    exercise_text = st.sidebar.text_input("Exercise name", value="").strip()
    arm_choice = st.sidebar.selectbox("Selected arm", ["All", "left", "right"])
    start_date = st.sidebar.date_input("From date", value=None)
    end_date = st.sidebar.date_input("To date", value=None)
    st.header(athlete["athlete_name"])
    st.caption(
        f"Athlete ID {athlete_id} · Age {athlete.get('age') if athlete.get('age') is not None else '—'} · "
        f"Height {athlete.get('height_cm') if athlete.get('height_cm') is not None else '—'} cm · "
        f"Weight {athlete.get('weight_kg') if athlete.get('weight_kg') is not None else '—'} kg"
    )

    if start_date and end_date and start_date > end_date:
        st.warning("The start date must be on or before the end date.")
        history = []
    else:
        try:
            history = get_athlete_workout_history(
                athlete_id,
                exercise_name=exercise_text or None,
                selected_arm=None if arm_choice == "All" else arm_choice,
                start_date=start_date,
                end_date=end_date,
            )
        except Exception:
            st.error("Workout history could not be loaded. Check the database connection and try again.")
            return
    history = scoped_sessions(history, athlete_id)

    if page == "Athlete overview":
        if is_demo_athlete(athlete):
            try:
                overview = get_athlete_overview(athlete_id)
            except Exception:
                st.error("Athlete analytics could not be loaded. Check the database connection and try again.")
                return
            if overview is None:
                st.warning("This athlete profile is no longer available. Refresh the page and select another athlete.")
                return
            st.info("Demo / Test profile: these records are not included in a real athlete's digital-twin baseline.")
            render_overview_metrics(st, overview)
        else:
            try:
                twin = get_athlete_digital_twin(athlete_id)
            except Exception:
                st.error("Athlete intelligence could not be loaded from stored records.")
                return
            if twin is None:
                st.warning("This athlete profile is no longer available. Refresh the page and select another athlete.")
                return
            render_overview_metrics(st, twin["overview"])
            overview_columns = st.columns(2)
            avg_fqs = twin["movement_signature"]["historical_fqs_baseline"]
            latest_tdi = twin["latest_session_tdi"]
            overview_columns[0].metric(
                "Average FQS",
                "Insufficient data" if avg_fqs is None else f"{avg_fqs:.1f} / 100",
            )
            overview_columns[1].metric(
                "Latest session TDI",
                "Insufficient data" if latest_tdi is None else f"{latest_tdi:.1f} / 100",
            )
            if twin["status"] == "insufficient_history":
                st.info("No stored Bicep Curl history is available yet for this athlete's biomechanical baseline.")
        st.subheader("Workouts matching current filters")
        render_history_table(st, history, athlete_id)
    elif page == "Workout history":
        render_history_table(st, history, athlete_id)
    elif page == "Session details":
        _render_session_details(athlete_id, history)
    elif page == "Technique Analysis":
        _render_technique_analysis_page(athlete_id, history)
    elif page == "Digital Twin Profile":
        _render_digital_twin(athlete_id)
    elif page == "IMU Workout History":
        _render_imu_workout_history(athlete_id, history, arm_choice)
    elif page == "Camera vs IMU Comparison":
        _render_camera_imu_comparison(athlete_id, history)
    elif page == "Experimental Camera–IMU DBCI":
        _render_experimental_dbci_page(athlete_id, history)
    elif page == "Performance Balance Score":
        _render_performance_balance_page(athlete_id, history)
    elif page == "Fatigue Adaptation Score":
        _render_fatigue_adaptation_page(athlete_id, history)
    elif page == "Experimental Technique Risk Indicator":
        _render_technique_risk_page(athlete_id, history)
    else:
        _render_comparison(athlete_id, history)


if __name__ == "__main__":
    main()
