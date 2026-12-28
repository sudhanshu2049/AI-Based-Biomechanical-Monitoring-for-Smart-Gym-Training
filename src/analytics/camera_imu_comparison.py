"""Read-only camera/IMU repetition synchronization and comparison service.

The pure comparison functions accept in-memory repetition events. Database
helpers below expose what is currently persisted for one athlete-owned session;
raw IMU rows are not mistaken for derived IMU angles or repetitions.
"""

from datetime import datetime, timedelta, timezone
import math

from src.database.queries import (
    get_imu_sensor_data,
    get_record_by_id,
    get_repetition_records,
)


def _finite_number(value, name, *, allow_zero=True):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number")
    if value < 0 or (not allow_zero and value == 0):
        qualifier = "non-negative" if allow_zero else "positive"
        raise ValueError(f"{name} must be {qualifier}")
    return float(value)


def _signed_finite_number(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number")
    return float(value)


def _as_utc_datetime(value, *, naive_utc_offset_minutes=None):
    """Parse a datetime/ISO string; naive timestamps require explicit offset.

    ``naive_utc_offset_minutes`` is local clock minus UTC. For example,
    ``330`` means a naive local timestamp is UTC+05:30 and is normalized by
    subtracting 330 minutes.
    """
    if isinstance(value, str):
        normalized = value.strip()
        if not normalized:
            raise ValueError("timestamp is empty")
        if normalized.endswith(("Z", "z")):
            normalized = normalized[:-1] + "+00:00"
        try:
            value = datetime.fromisoformat(normalized)
        except ValueError as exc:
            raise ValueError("timestamp must be ISO-8601") from exc
    if not isinstance(value, datetime):
        raise ValueError("timestamp must be a datetime or ISO-8601 string")
    if value.tzinfo is None or value.utcoffset() is None:
        if naive_utc_offset_minutes is None:
            raise ValueError("naive timestamp requires an explicit UTC offset")
        offset = _signed_finite_number(naive_utc_offset_minutes, "naive_utc_offset_minutes")
        value = value.replace(tzinfo=timezone.utc) - timedelta(minutes=offset)
    return value.astimezone(timezone.utc)


def _event_timestamp(
    event,
    *,
    naive_utc_offset_minutes=None,
    elapsed_anchor=None,
):
    for key in ("timestamp", "recorded_at", "completed_at", "ended_at"):
        if event.get(key) is not None:
            return _as_utc_datetime(
                event[key], naive_utc_offset_minutes=naive_utc_offset_minutes
            )
    if event.get("timestamp_epoch_seconds") is not None:
        seconds = _finite_number(event["timestamp_epoch_seconds"], "timestamp_epoch_seconds")
        return datetime.fromtimestamp(seconds, tz=timezone.utc)
    elapsed_ms = event.get("ended_at_ms", event.get("elapsed_ms"))
    if elapsed_ms is not None:
        if isinstance(elapsed_ms, bool) or not isinstance(elapsed_ms, int) or elapsed_ms < 0:
            raise ValueError("elapsed millisecond timestamp must be a non-negative integer")
        if elapsed_anchor is None:
            raise ValueError("elapsed IMU timestamp requires an explicit wall-clock anchor")
        anchor = _as_utc_datetime(
            elapsed_anchor, naive_utc_offset_minutes=naive_utc_offset_minutes
        )
        return anchor + timedelta(milliseconds=elapsed_ms)
    raise ValueError("event has no supported timestamp field")


def normalize_event_timestamp(event, *, naive_utc_offset_minutes=None, elapsed_anchor=None):
    """Public timestamp normalizer returning an aware UTC datetime."""
    if not isinstance(event, dict):
        raise ValueError("event must be a mapping")
    return _event_timestamp(
        event,
        naive_utc_offset_minutes=naive_utc_offset_minutes,
        elapsed_anchor=elapsed_anchor,
    )


def _metric(event, keys, *, allow_zero=True):
    for key in keys:
        value = event.get(key)
        if value is None:
            continue
        try:
            return _finite_number(value, key, allow_zero=allow_zero)
        except ValueError:
            return None
    return None


def _best_path(left, right):
    """Prefer the path with more matches, then the smallest total time error."""
    if left is None:
        return right
    if right is None:
        return left
    if left[0] != right[0]:
        return left if left[0] > right[0] else right
    if not math.isclose(left[1], right[1], abs_tol=1e-12):
        return left if left[1] < right[1] else right
    # Stable deterministic tie-break: prefer the path with lexicographically
    # earlier source indices.
    return left if left[2] <= right[2] else right


def compare_repetition_events(
    camera_events,
    imu_events,
    *,
    imu_clock_offset_seconds=None,
    imu_latency_seconds=0.0,
    imu_drift_ppm=0.0,
    imu_drift_anchor=None,
    imu_elapsed_anchor=None,
    tolerance_seconds=1.0,
    naive_utc_offset_minutes=None,
    max_event_age_seconds=None,
    reference_time=None,
):
    """Synchronize event sequences one-to-one and compare valid metrics.

    The explicit clock offset is **added** to IMU timestamps to express them
    on the camera clock. ``imu_latency_seconds`` is subtracted when supplied
    timestamps represent receipt times. Drift is corrected as
    ``(imu_time - drift_anchor) * ppm / 1e6``. No clock offset is assumed: if
    ``imu_clock_offset_seconds`` is omitted, events are left unmatched.

    Event timestamp fields may be timezone-aware ``datetime``/ISO-8601 values,
    ``timestamp_epoch_seconds``, or elapsed milliseconds. Elapsed values need
    an explicit wall-clock anchor. Naive datetimes likewise need the caller to
    provide their UTC offset. Repetition metrics are taken from camera
    ``rom``/``duration_seconds`` and IMU ``rom_degrees``/``total_duration_seconds``.
    """
    if not isinstance(camera_events, (list, tuple)) or not isinstance(imu_events, (list, tuple)):
        raise ValueError("camera_events and imu_events must be sequences")
    tolerance = _finite_number(tolerance_seconds, "tolerance_seconds")
    latency = _finite_number(imu_latency_seconds, "imu_latency_seconds")
    drift = imu_drift_ppm
    if isinstance(drift, bool) or not isinstance(drift, (int, float)) or not math.isfinite(drift):
        raise ValueError("imu_drift_ppm must be a finite number")
    offset = None if imu_clock_offset_seconds is None else _signed_finite_number(
        imu_clock_offset_seconds, "imu_clock_offset_seconds"
    )
    max_age = None if max_event_age_seconds is None else _finite_number(
        max_event_age_seconds, "max_event_age_seconds"
    )
    now = None
    if reference_time is not None:
        now = _as_utc_datetime(
            reference_time, naive_utc_offset_minutes=naive_utc_offset_minutes
        ).timestamp()
    if max_age is not None and now is None:
        raise ValueError("reference_time is required when max_event_age_seconds is configured")
    drift_anchor_seconds = None
    if drift != 0:
        if imu_drift_anchor is None:
            raise ValueError("imu_drift_anchor is required when imu_drift_ppm is nonzero")
        drift_anchor_seconds = _as_utc_datetime(
            imu_drift_anchor, naive_utc_offset_minutes=naive_utc_offset_minutes
        ).timestamp()

    camera_valid, camera_invalid = _prepare_events(
        camera_events,
        source="camera",
        naive_utc_offset_minutes=naive_utc_offset_minutes,
        elapsed_anchor=None,
        now=now,
        max_age=max_age,
    )
    imu_valid, imu_invalid = _prepare_events(
        imu_events,
        source="imu",
        naive_utc_offset_minutes=naive_utc_offset_minutes,
        elapsed_anchor=imu_elapsed_anchor,
        now=now,
        max_age=max_age,
    )

    if offset is not None:
        for item in imu_valid:
            raw_seconds = item["timestamp"].timestamp()
            drift_seconds = (
                (raw_seconds - drift_anchor_seconds) * float(drift) / 1_000_000.0
                if drift_anchor_seconds is not None
                else 0.0
            )
            corrected_seconds = raw_seconds + offset - latency + drift_seconds
            item["corrected_seconds"] = corrected_seconds
    for item in camera_valid:
        item["corrected_seconds"] = item["timestamp"].timestamp()

    camera_valid.sort(key=lambda row: (row["corrected_seconds"], row["index"]))
    imu_valid.sort(key=lambda row: (row.get("corrected_seconds", float("inf")), row["index"]))
    pairs = []
    if offset is not None:
        pairs = _ordered_one_to_one_matches(camera_valid, imu_valid, tolerance)

    matched_camera = {camera_index for camera_index, _, _ in pairs}
    matched_imu = {imu_index for _, imu_index, _ in pairs}
    camera_unmatched = list(camera_invalid)
    imu_unmatched = list(imu_invalid)
    if offset is None:
        camera_unmatched += [_unmatched(item, "clock_offset_unconfigured") for item in camera_valid]
        imu_unmatched += [_unmatched(item, "clock_offset_unconfigured") for item in imu_valid]
    else:
        for item in camera_valid:
            if item["index"] not in matched_camera:
                camera_unmatched.append(_unmatched(item, "outside_tolerance_or_no_imu_match"))
        for item in imu_valid:
            if item["index"] not in matched_imu:
                imu_unmatched.append(_unmatched(item, "outside_tolerance_or_no_camera_match"))

    matched_rows = []
    rom_differences = []
    duration_differences = []
    residuals = []
    for camera_index, imu_index, residual in pairs:
        camera = camera_valid_by_index(camera_valid, camera_index)
        imu = camera_valid_by_index(imu_valid, imu_index)
        camera_rom = _metric(camera["event"], ("rom", "rom_degrees"))
        imu_rom = _metric(imu["event"], ("rom_degrees", "rom"))
        camera_duration = _metric(
            camera["event"], ("duration_seconds", "total_duration_seconds"), allow_zero=False
        )
        imu_duration = _metric(
            imu["event"], ("total_duration_seconds", "duration_seconds"), allow_zero=False
        )
        rom_abs = abs(camera_rom - imu_rom) if camera_rom is not None and imu_rom is not None else None
        rom_relative = (
            100.0 * rom_abs / abs(camera_rom)
            if rom_abs is not None and camera_rom not in (None, 0.0)
            else None
        )
        duration_delta = imu_duration - camera_duration if camera_duration is not None and imu_duration is not None else None
        duration_abs = abs(duration_delta) if duration_delta is not None else None
        if rom_abs is not None:
            rom_differences.append(rom_abs)
        if duration_abs is not None:
            duration_differences.append(duration_abs)
        confidence = 1.0 if tolerance == 0 and residual == 0 else (
            max(0.0, 1.0 - residual / tolerance) if tolerance > 0 else 0.0
        )
        residuals.append(residual)
        matched_rows.append(
            {
                "camera_event_id": _event_id(camera["event"], camera_index),
                "imu_event_id": _event_id(imu["event"], imu_index),
                "camera_timestamp_utc": datetime.fromtimestamp(camera["corrected_seconds"], timezone.utc),
                "imu_timestamp_utc_corrected": datetime.fromtimestamp(imu["corrected_seconds"], timezone.utc),
                "timestamp_difference_seconds": residual,
                "synchronization_confidence": confidence,
                "matching_status": "matched_within_tolerance",
                "camera_rom_degrees": camera_rom,
                "imu_rom_degrees": imu_rom,
                "absolute_rom_difference_degrees": rom_abs,
                "relative_rom_difference_percent_of_camera": rom_relative,
                "camera_duration_seconds": camera_duration,
                "imu_duration_seconds": imu_duration,
                "duration_difference_seconds_imu_minus_camera": duration_delta,
                "absolute_duration_difference_seconds": duration_abs,
            }
        )

    camera_count = len(camera_valid) + sum(1 for row in camera_invalid if row.get("count_as_event"))
    imu_count = len(imu_valid) + sum(1 for row in imu_invalid if row.get("count_as_event"))
    denominator = max(camera_count, imu_count)
    matched_percentage = 100.0 * len(matched_rows) / denominator if denominator else None
    count_agreement_percentage = (
        100.0 * (1.0 - abs(camera_count - imu_count) / denominator)
        if denominator
        else None
    )
    if offset is None:
        status = "clock_offset_unconfigured"
    elif not camera_count and not imu_count:
        status = "no_repetitions"
    elif (
        len(matched_rows) == camera_count == imu_count
        and not camera_unmatched
        and not imu_unmatched
    ):
        status = "all_events_matched"
    elif matched_rows:
        status = "partial_match"
    else:
        status = "no_matches_within_tolerance"
    return {
        "status": status,
        "clock_offset_configured": offset is not None,
        "clock_model": {
            "imu_clock_offset_seconds_added": offset,
            "imu_latency_seconds_subtracted": latency,
            "imu_drift_ppm": float(drift),
            "matching_tolerance_seconds": tolerance,
        },
        "camera_repetition_count": camera_count,
        "imu_repetition_count": imu_count,
        "count_discrepancy_imu_minus_camera": imu_count - camera_count,
        "count_agrees": camera_count == imu_count,
        "count_agreement_percentage": count_agreement_percentage,
        "matched_repetition_count": len(matched_rows),
        "matched_repetition_percentage": matched_percentage,
        "unmatched_camera_count": len(camera_unmatched),
        "unmatched_imu_count": len(imu_unmatched),
        "mean_timestamp_residual_seconds": _mean(residuals),
        "mean_synchronization_confidence": _mean(
            row["synchronization_confidence"] for row in matched_rows
        ),
        "mean_absolute_rom_difference_degrees": _mean(rom_differences),
        "mean_absolute_duration_difference_seconds": _mean(duration_differences),
        "matched_repetitions": matched_rows,
        "unmatched_camera_events": camera_unmatched,
        "unmatched_imu_events": imu_unmatched,
        "metric_note": "Descriptive cross-modal differences only; neither modality is treated as ground truth.",
    }


def _prepare_events(events, *, source, naive_utc_offset_minutes, elapsed_anchor, now, max_age):
    valid = []
    invalid = []
    for index, event in enumerate(events):
        if not isinstance(event, dict):
            invalid.append({"event_index": index, "reason": "invalid_event"})
            continue
        if event.get("valid") is False:
            invalid.append({"event_index": index, "event_id": _event_id(event, index), "reason": "invalid_measurement"})
            continue
        try:
            timestamp = _event_timestamp(
                event,
                naive_utc_offset_minutes=naive_utc_offset_minutes,
                elapsed_anchor=elapsed_anchor if source == "imu" else None,
            )
        except (ValueError, OverflowError, OSError):
            invalid.append({
                "event_index": index,
                "event_id": _event_id(event, index),
                "reason": "invalid_or_unavailable_timestamp",
                "count_as_event": True,
            })
            continue
        if max_age is not None and now - timestamp.timestamp() > max_age:
            invalid.append({
                "event_index": index,
                "event_id": _event_id(event, index),
                "reason": "stale_event",
                "count_as_event": True,
            })
            continue
        valid.append({"index": index, "event": event, "timestamp": timestamp})
    return valid, invalid


def _ordered_one_to_one_matches(camera, imu, tolerance):
    rows, columns = len(camera), len(imu)
    dp = [[(0, 0.0, ()) for _ in range(columns + 1)] for _ in range(rows + 1)]
    for i in range(1, rows + 1):
        for j in range(1, columns + 1):
            best = _best_path(dp[i - 1][j], dp[i][j - 1])
            residual = abs(camera[i - 1]["corrected_seconds"] - imu[j - 1]["corrected_seconds"])
            if residual <= tolerance:
                previous = dp[i - 1][j - 1]
                matched = (
                    previous[0] + 1,
                    previous[1] + residual,
                    previous[2] + ((camera[i - 1]["index"], imu[j - 1]["index"], residual),),
                )
                best = _best_path(best, matched)
            dp[i][j] = best
    return list(dp[rows][columns][2])


def camera_valid_by_index(rows, index):
    for row in rows:
        if row["index"] == index:
            return row
    raise KeyError(index)


def _event_id(event, index):
    return event.get("rep_number", event.get("repetition_number", event.get("rep_id", index + 1)))


def _unmatched(row, reason):
    return {"event_index": row["index"], "event_id": _event_id(row["event"], row["index"]), "reason": reason}


def _mean(values):
    sequence = list(values)
    return sum(sequence) / len(sequence) if sequence else None


def get_camera_imu_session_snapshot(athlete_id, session_id):
    """Return read-only stored data for a session without inventing IMU reps.

    The current schema persists camera repetition summaries and raw IMU sensor
    rows, but not IMU-derived angles/repetition events. The snapshot therefore
    exposes camera records and only a bounded raw-sample presence check.
    """
    if isinstance(athlete_id, bool) or not isinstance(athlete_id, int) or athlete_id <= 0:
        raise ValueError("athlete_id must be a positive integer")
    if isinstance(session_id, bool) or not isinstance(session_id, int) or session_id <= 0:
        raise ValueError("session_id must be a positive integer")
    session = get_record_by_id("workout_sessions", session_id)
    if session is None or session.get("athlete_id") != athlete_id:
        return None
    camera_events = get_repetition_records(
        {"session_id": session_id}, limit=None, order_by="rep_number", descending=False
    )
    latest_imu = get_imu_sensor_data(
        {"session_id": session_id}, limit=1, order_by="recorded_at", descending=True
    )
    return {
        "athlete_id": athlete_id,
        "session_id": session_id,
        "session": session,
        "camera_repetition_count": len(camera_events),
        "camera_repetitions": camera_events,
        "imu_raw_samples_available": bool(latest_imu),
        "latest_imu_raw_sample": latest_imu[0] if latest_imu else None,
        "imu_repetition_count": None,
        "synchronization_status": "unavailable_no_persisted_imu_angle_or_repetition_events",
        "comparison": None,
        "limitations": [
            "Camera repetition timestamps are host wall-clock timestamps recorded at repetition completion.",
            "Stage 5 IMU repetition events use elapsed ESP32 time and are not persisted in the current schema.",
            "The IMU database table contains raw readings, not aligned Stage 4 elbow angles or Stage 5 repetition summaries.",
            "A clock offset and, when relevant, receive-latency correction must be measured and configured before matching.",
            "Neither camera nor IMU values are treated as ground truth.",
        ],
    }
