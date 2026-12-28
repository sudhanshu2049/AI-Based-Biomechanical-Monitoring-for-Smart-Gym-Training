"""Plotly figures for measured time series and calculated comparisons."""

import math

import plotly.express as px
import plotly.graph_objects as go


def imu_gyroscope_axes_figure(rows, *, session_id):
    """Plot raw gyro X/Y/Z samples by sensor, retaining time and session context."""
    figure = go.Figure()
    for sensor in ("bicep", "forearm"):
        sensor_rows = [
            row for row in rows
            if row.get("session_id") == session_id
            and row.get("sensor_position") == sensor
            and row.get("recorded_at") is not None
        ]
        for axis, label in (("gyroscope_x", "X"), ("gyroscope_y", "Y"), ("gyroscope_z", "Z")):
            valid = [
                row for row in sensor_rows
                if isinstance(row.get(axis), (int, float))
                and not isinstance(row.get(axis), bool)
                and math.isfinite(row[axis])
            ]
            if valid:
                figure.add_trace(go.Scatter(
                    x=[row["recorded_at"] for row in valid],
                    y=[row[axis] for row in valid],
                    mode="lines+markers",
                    name=f"{sensor.title()} gyro {label}",
                    customdata=[[row["session_id"], sensor] for row in valid],
                    hovertemplate="%{x}<br>%{y:.3f} deg/s<br>Session %{customdata[0]} · %{customdata[1]}<extra></extra>",
                ))
    if not figure.data:
        return None
    figure.update_layout(
        title=f"Raw gyroscope X/Y/Z · Session {session_id}",
        xaxis_title="Timestamp",
        yaxis_title="Angular velocity (deg/s)",
        legend_title="Sensor and axis",
    )
    return figure


def imu_magnitude_figure(rows, *, magnitude_column, title, units, session_id):
    """Plot an available raw-derived magnitude per sensor and session."""
    figure = go.Figure()
    for sensor in ("bicep", "forearm"):
        valid = [
            row for row in rows
            if row.get("session_id") == session_id
            and row.get("sensor_position") == sensor
            and row.get("recorded_at") is not None
            and isinstance(row.get(magnitude_column), (int, float))
            and not isinstance(row.get(magnitude_column), bool)
            and math.isfinite(row[magnitude_column])
        ]
        if valid:
            figure.add_trace(go.Scatter(
                x=[row["recorded_at"] for row in valid],
                y=[row[magnitude_column] for row in valid],
                mode="lines+markers",
                name=sensor.title(),
                customdata=[[row["session_id"], sensor] for row in valid],
                hovertemplate="%{x}<br>%{y:.3f} " + units + "<br>Session %{customdata[0]} · %{customdata[1]}<extra></extra>",
            ))
    if not figure.data:
        return None
    figure.update_layout(title=f"{title} · Session {session_id}", xaxis_title="Timestamp", yaxis_title=units)
    return figure


def angle_measurement_figure(measurements, *, angle_column, title, session_id):
    """Create one timestamped chart for a measured angle series, or return None."""
    rows = [
        row for row in measurements
        if row.get("recorded_at") is not None and row.get(angle_column) is not None
    ]
    if not rows:
        return None
    figure = px.line(
        rows,
        x="recorded_at",
        y=angle_column,
        markers=True,
        title=f"{title} · Session {session_id}",
        labels={"recorded_at": "Recorded at", angle_column: f"{title} (degrees)"},
        hover_data={"session_id": True, "recorded_at": True},
    )
    figure.update_layout(xaxis_title="Timestamp", yaxis_title=f"{title} (degrees)")
    return figure


def movement_phase_figure(distribution, *, session_id):
    """Create a chart from the analytics service's phase distribution."""
    if not distribution:
        return None
    phases = list(distribution)
    figure = px.bar(
        x=phases,
        y=[distribution[phase]["count"] for phase in phases],
        title=f"Movement phase samples · Session {session_id}",
        labels={"x": "Movement phase", "y": "Measured sample count"},
    )
    return figure


def comparison_figures(comparison):
    """Return separate measured phase means and calculated phase differences."""
    first = comparison["first_session"]
    second = comparison["second_session"]
    phase_changes = comparison["changes_second_minus_first"][
        "elbow_angle_pattern_by_phase_degrees"
    ]
    phases = sorted(
        set(first["elbow_angle_pattern_by_phase"])
        | set(second["elbow_angle_pattern_by_phase"])
    )
    measured = None
    if phases:
        measured = go.Figure()
        for session in (first, second):
            values = session["elbow_angle_pattern_by_phase"]
            measured.add_trace(
                go.Scatter(
                    x=phases,
                    y=[values.get(phase) for phase in phases],
                    mode="lines+markers",
                    name=f"Session {session['session_id']} measured mean",
                )
            )
        measured.update_layout(
            title="Measured mean elbow angle by movement phase",
            xaxis_title="Movement phase",
            yaxis_title="Mean elbow angle (degrees)",
        )

    differences = None
    known = [(phase, value) for phase, value in phase_changes.items() if value is not None]
    if known:
        differences = px.bar(
            x=[phase for phase, _ in known],
            y=[value for _, value in known],
            title="Calculated elbow-angle differences (second − first)",
            labels={"x": "Movement phase", "y": "Angle difference (degrees)"},
        )
        differences.add_hline(y=0, line_dash="dash", line_color="gray")
    return measured, differences


def repetition_score_figures(repetition_results):
    """Return repetition-indexed FQS and TDI charts with missing scores omitted."""
    rows = [
        {
            "Repetition": row.get("rep_number"),
            "FQS": row.get("fqs"),
            "TDI": row.get("tdi"),
        }
        for row in repetition_results
    ]
    fqs_rows = [row for row in rows if row["Repetition"] is not None and row["FQS"] is not None]
    tdi_rows = [row for row in rows if row["Repetition"] is not None and row["TDI"] is not None]
    fqs = (
        px.line(fqs_rows, x="Repetition", y="FQS", markers=True, title="Form Quality Score by repetition")
        if fqs_rows else None
    )
    if fqs is not None:
        fqs.update_layout(xaxis_title="Repetition", yaxis_title="FQS (0–100)", yaxis_range=[0, 100])
    tdi = (
        px.line(tdi_rows, x="Repetition", y="TDI", markers=True, title="Technique Degradation Index by repetition")
        if tdi_rows else None
    )
    if tdi is not None:
        tdi.update_layout(xaxis_title="Repetition", yaxis_title="TDI (0–100)", yaxis_range=[0, 100])
    return fqs, tdi


def technique_issue_figure(issue_summary):
    """Show counts of measured technique issues, or return None when empty."""
    if not issue_summary:
        return None
    labels = [entry["label"] for entry in issue_summary.values()]
    counts = [entry["count"] for entry in issue_summary.values()]
    return px.bar(
        x=labels,
        y=counts,
        title="Observed technique issue counts",
        labels={"x": "Classification", "y": "Repetition count"},
    )


def athlete_trend_figure(trends, *, metric, title, y_axis_title):
    """Plot stored-session aggregates by time/session ID without filling gaps."""
    rows = [
        row for row in trends
        if row.get(metric) is not None
    ]
    if not rows:
        return None
    figure = px.line(
        rows,
        x="start_time",
        y=metric,
        markers=True,
        hover_data={"session_id": True, "selected_arm": True, "start_time": True},
        title=title,
        labels={"start_time": "Workout date", metric: y_axis_title},
    )
    figure.update_layout(xaxis_title="Workout date", yaxis_title=y_axis_title)
    return figure


def shoulder_excursion_figure(repetition_results):
    """Plot only repetitions with enough timestamp-associated shoulder samples."""
    rows = [
        {
            "Repetition": row.get("rep_number"),
            "Shoulder excursion": row.get("components", {}).get("shoulder", {}).get("excursion_degrees"),
        }
        for row in repetition_results
        if row.get("rep_number") is not None
        and row.get("components", {}).get("shoulder", {}).get("excursion_degrees") is not None
    ]
    if not rows:
        return None
    figure = px.bar(
        rows,
        x="Repetition",
        y="Shoulder excursion",
        title="Measured shoulder-angle excursion by repetition",
        labels={"Repetition": "Repetition", "Shoulder excursion": "Shoulder excursion (degrees)"},
    )
    return figure


def pbs_component_figure(result):
    """Show parity scores for the components actually included in a PBS."""
    if not isinstance(result, dict) or result.get("score") is None:
        return None
    components = result.get("camera_components", {})
    labels = []
    scores = []
    for key, row in components.items():
        labels.append(f"Camera {key.replace('_', ' ').title()}")
        scores.append(row["balance_score"])
    for key, row in result.get("imu_components", {}).items():
        labels.append(f"IMU {key.title()} angular-speed parity")
        scores.append(row["balance_score"])
    if not labels:
        return None
    figure = px.bar(
        x=labels,
        y=scores,
        title="Included left/right parity components",
        labels={"x": "Measured component", "y": "Parity score (0–100)"},
        range_y=[0, 100],
    )
    figure.add_hline(y=result["score"], line_dash="dash", line_color="white")
    figure.update_layout(yaxis_title="Parity score (0–100)")
    return figure


def fas_component_figure(result):
    """Plot dimensionless calculated deterioration penalties included in FAS."""
    if not isinstance(result, dict) or result.get("score") is None:
        return None
    rows = []
    for key, values in result.get("components", {}).items():
        penalty = values.get("penalty")
        if isinstance(penalty, (int, float)) and math.isfinite(penalty):
            rows.append({"Component": key.replace("_", " ").title(), "Penalty": penalty})
    if not rows:
        return None
    figure = px.bar(
        rows,
        x="Component",
        y="Penalty",
        title="Calculated deterioration penalties by camera component",
        range_y=[0, 1],
    )
    return figure


def technique_risk_trend_figure(result):
    """Plot rolling experimental indicator values; the y-axis is not probability."""
    if not isinstance(result, dict):
        return None
    points = [
        row for row in result.get("trend", [])
        if isinstance(row.get("through_rep_number"), (int, float))
        and isinstance(row.get("score"), (int, float))
        and math.isfinite(row["score"])
    ]
    if not points:
        return None
    figure = px.line(
        points,
        x="through_rep_number",
        y="score",
        markers=True,
        title="Rolling experimental technique-pattern indicator",
        labels={
            "through_rep_number": "Latest repetition in comparison window",
            "score": "Experimental index (0–100; not probability)",
        },
    )
    figure.update_layout(yaxis_range=[0, 100])
    return figure


def camera_imu_angle_figure(result):
    """Overlay synchronized neutral-relative camera and preliminary IMU angles."""
    pairs = result.get("paired_samples", []) if isinstance(result, dict) else []
    if not pairs:
        return None
    origin = pairs[0]["host_monotonic_seconds"]
    x = [row["host_monotonic_seconds"] - origin for row in pairs]
    figure = go.Figure()
    figure.add_trace(go.Scatter(
        x=x, y=[row["camera_angle_degrees"] for row in pairs],
        mode="lines+markers", name="MediaPipe 3D world landmarks · neutral-relative",
    ))
    figure.add_trace(go.Scatter(
        x=x, y=[row["imu_angle_degrees"] for row in pairs],
        mode="lines+markers", name="IMU · preliminary configured-axis",
    ))
    figure.update_layout(
        title=f"MediaPipe 3D and IMU elbow-angle estimates · Session {result.get('session_id')}",
        xaxis_title="Seconds from first matched sample (shared host monotonic clock)",
        yaxis_title="Neutral-relative flexion estimate (degrees)",
    )
    return figure


def camera_imu_difference_figure(result):
    """Show absolute differences only for synchronized/interpolated pairs."""
    pairs = result.get("paired_samples", []) if isinstance(result, dict) else []
    if not pairs:
        return None
    origin = pairs[0]["host_monotonic_seconds"]
    return px.line(
        x=[row["host_monotonic_seconds"] - origin for row in pairs],
        y=[row["absolute_difference_degrees"] for row in pairs],
        markers=True,
        title=f"Absolute camera–IMU angle difference · Session {result.get('session_id')}",
        labels={
            "x": "Seconds from first matched sample",
            "y": "Absolute difference (degrees)",
        },
    )


def max30100_measurement_figure(rows, *, session_id, measurement):
    """Plot one validated MAX30100 estimate series for a single session."""
    fields = {
        "heart_rate_bpm": ("heart_rate_valid", "Heart rate", "beats/min"),
        "spo2_percent": ("spo2_valid", "SpO2", "%"),
    }
    if measurement not in fields:
        raise ValueError("measurement must be 'heart_rate_bpm' or 'spo2_percent'")
    validity_field, title, units = fields[measurement]
    points = [
        row for row in rows
        if row.get("session_id") == session_id
        and row.get("recorded_at") is not None
        and row.get(validity_field) is True
        and isinstance(row.get(measurement), (int, float))
        and not isinstance(row.get(measurement), bool)
        and math.isfinite(row[measurement])
    ]
    if not points:
        return None
    figure = go.Figure(go.Scatter(
        x=[row["recorded_at"] for row in points],
        y=[row[measurement] for row in points],
        mode="lines+markers",
        name=f"MAX30100 {title}",
        customdata=[[row["session_id"], row.get("sensor_id", "MAX30100")] for row in points],
        hovertemplate=f"%{{x}}<br>%{{y:.1f}} {units}<br>Session %{{customdata[0]}} | %{{customdata[1]}}<extra></extra>",
    ))
    figure.update_layout(
        title=f"MAX30100 {title} | Session {session_id}",
        xaxis_title="Recorded at (host time mapped from ESP32 elapsed timestamp)",
        yaxis_title=units,
    )
    return figure
