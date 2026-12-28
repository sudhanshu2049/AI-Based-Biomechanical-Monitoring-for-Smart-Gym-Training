
"""Joint and segment angle calculation utilities.

AI Biomechanical Digital Twin
Exercise: Bicep Curl
"""

import math


def calculate_angle(a, b, c):
    """
    Calculate the angle at point B using three 2D points.
    Returns an angle between 0 and 180 degrees,
    or None if the geometry is invalid.
    """

    # Vectors from joint B
    vector_1 = (a[0] - b[0], a[1] - b[1])
    vector_2 = (c[0] - b[0], c[1] - b[1])

    # Check for overlapping or invalid landmarks
    length_1 = math.hypot(*vector_1)
    length_2 = math.hypot(*vector_2)

    if length_1 < 1e-6 or length_2 < 1e-6:
        return None

    angle_1 = math.atan2(vector_1[1], vector_1[0])
    angle_2 = math.atan2(vector_2[1], vector_2[0])

    angle = abs(math.degrees(angle_2 - angle_1))

    if angle > 180:
        angle = 360 - angle

    return round(angle, 2)


def get_landmark_coordinates(landmarks, landmark_id, frame_shape):
    """Convert normalized MediaPipe coordinates into pixel coordinates."""

    height, width = frame_shape[:2]
    landmark = landmarks[landmark_id]

    if landmark.visibility < 0.5:
        return None

    x = int(landmark.x * width)
    y = int(landmark.y * height)

    return (x, y)


def calculate_elbow_angle(landmarks, side, frame_shape):
    """Calculate elbow flexion angle."""

    landmark_ids = {
        "left": (11, 13, 15),
        "right": (12, 14, 16)
    }

    if side not in landmark_ids:
        raise ValueError("Side must be left or right")

    shoulder_id, elbow_id, wrist_id = landmark_ids[side]

    shoulder = get_landmark_coordinates(
        landmarks, shoulder_id, frame_shape
    )

    elbow = get_landmark_coordinates(
        landmarks, elbow_id, frame_shape
    )

    wrist = get_landmark_coordinates(
        landmarks, wrist_id, frame_shape
    )

    if any(point is None for point in (shoulder, elbow, wrist)):
        return None

    return calculate_angle(shoulder, elbow, wrist)


def calculate_elbow_angle_3d(world_landmarks, side, *, min_visibility=0.5):
    """Return the 3D shoulder-elbow-wrist included angle in degrees.

    ``world_landmarks`` is MediaPipe Pose's ``pose_world_landmarks.landmark``
    sequence. Its coordinates are model-estimated metres in MediaPipe's
    hip-centred world frame; the angle is translation/scale invariant. This is
    separate from :func:`calculate_elbow_angle`, which uses 2D image pixels.
    MediaPipe world landmarks are estimates, not ground truth.
    """
    if side not in ("left", "right"):
        raise ValueError("Side must be 'left' or 'right'")
    if (
        isinstance(min_visibility, bool)
        or not isinstance(min_visibility, (int, float))
        or not math.isfinite(min_visibility)
        or not 0.0 <= min_visibility <= 1.0
    ):
        raise ValueError("min_visibility must be finite and between 0 and 1")
    if world_landmarks is None:
        return None
    if hasattr(world_landmarks, "landmark"):
        world_landmarks = world_landmarks.landmark

    ids = {"left": (11, 13, 15), "right": (12, 14, 16)}[side]
    if len(world_landmarks) <= max(ids):
        return None

    points = []
    for index in ids:
        landmark = world_landmarks[index]
        visibility = getattr(landmark, "visibility", None)
        coords = tuple(getattr(landmark, axis, None) for axis in ("x", "y", "z"))
        if (
            isinstance(visibility, bool)
            or not isinstance(visibility, (int, float))
            or not math.isfinite(visibility)
            or visibility < min_visibility
            or any(
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                for value in coords
            )
        ):
            return None
        points.append(tuple(float(value) for value in coords))

    shoulder, elbow, wrist = points
    upper = tuple(a - b for a, b in zip(shoulder, elbow))
    forearm = tuple(a - b for a, b in zip(wrist, elbow))
    upper_norm = math.sqrt(sum(value * value for value in upper))
    forearm_norm = math.sqrt(sum(value * value for value in forearm))
    if upper_norm < 1e-9 or forearm_norm < 1e-9:
        return None
    cosine = sum(a * b for a, b in zip(upper, forearm)) / (upper_norm * forearm_norm)
    angle = math.degrees(math.acos(max(-1.0, min(1.0, cosine))))
    return round(angle, 2)


def calculate_shoulder_angle(landmarks, side, frame_shape):
    """Calculate upper-arm orientation relative to the torso."""

    landmark_ids = {
        "left": (23, 11, 13),
        "right": (24, 12, 14)
    }

    if side not in landmark_ids:
        raise ValueError("Side must be left or right")

    hip_id, shoulder_id, elbow_id = landmark_ids[side]

    hip = get_landmark_coordinates(
        landmarks, hip_id, frame_shape
    )

    shoulder = get_landmark_coordinates(
        landmarks, shoulder_id, frame_shape
    )

    elbow = get_landmark_coordinates(
        landmarks, elbow_id, frame_shape
    )

    if any(point is None for point in (hip, shoulder, elbow)):
        return None

    return calculate_angle(hip, shoulder, elbow)
