"""MAX30100 analytics and chart isolation checks."""

import unittest
from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import Mock, patch

from src.analytics.imu_workout_analytics import get_session_max30100_analysis
from src.database.data_logger import save_max30100_sensor_data
from src.dashboard.visualizations import max30100_measurement_figure
import src.dashboard.app as dashboard_app

STAMP = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)


class Max30100AnalyticsTests(unittest.TestCase):
    @patch("src.analytics.imu_workout_analytics.get_max30100_sensor_data")
    @patch("src.analytics.imu_workout_analytics.get_record_by_id")
    def test_session_scoped_summary_excludes_invalid_estimates(self, get_session, get_rows):
        get_session.return_value = {"session_id": 12, "athlete_id": 5}
        get_rows.return_value = [
            {"recorded_at": STAMP, "timestamp_ms": 1000,
             "heart_rate_bpm": 72.5, "spo2_percent": 98,
             "valid": True, "heart_rate_valid": True, "spo2_valid": True,
             "signal_quality": "valid_prototype_estimate"},
            {"recorded_at": STAMP, "timestamp_ms": 2000,
             "heart_rate_bpm": None, "spo2_percent": None,
             "valid": False,
             "heart_rate_valid": False, "spo2_valid": False,
             "signal_quality": "waiting_for_recent_beat"},
        ]
        result = get_session_max30100_analysis(5, 12)
        self.assertEqual(result["status"], "available")
        self.assertEqual(result["sample_count"], 2)
        self.assertEqual(result["valid_reading_count"], 1)
        self.assertEqual(result["invalid_reading_count"], 1)
        self.assertEqual(result["minimum_heart_rate_bpm"], 72.5)
        self.assertEqual(result["maximum_heart_rate_bpm"], 72.5)
        self.assertEqual(result["latest_heart_rate"]["heart_rate_bpm"], 72.5)
        self.assertEqual(result["latest_spo2"]["spo2_percent"], 98)
        self.assertIsNone(result["time_series"][1]["heart_rate_bpm"])
        get_rows.assert_called_once_with(
            {"session_id": 12}, limit=None, order_by="recorded_at", descending=False
        )

    @patch("src.analytics.imu_workout_analytics.get_max30100_sensor_data")
    @patch("src.analytics.imu_workout_analytics.get_record_by_id")
    def test_other_athlete_cannot_retrieve_session_max30100_data(self, get_session, get_rows):
        get_session.return_value = {"session_id": 12, "athlete_id": 7}
        self.assertIsNone(get_session_max30100_analysis(5, 12))
        get_rows.assert_not_called()

    @patch("src.analytics.imu_workout_analytics.get_max30100_sensor_data")
    @patch("src.analytics.imu_workout_analytics.get_record_by_id")
    def test_empty_data_has_no_fabricated_metrics(self, get_session, get_rows):
        get_session.return_value = {"session_id": 12, "athlete_id": 5}
        get_rows.return_value = []
        result = get_session_max30100_analysis(5, 12)
        self.assertEqual(result["status"], "empty")
        self.assertEqual(result["valid_reading_count"], 0)
        self.assertEqual(result["invalid_reading_count"], 0)
        self.assertIsNone(result["average_heart_rate_bpm"])
        self.assertIsNone(result["average_spo2_percent"])

    @patch("src.database.data_logger.save_record")
    def test_database_helper_saves_only_consistent_sensor_values(self, save_record):
        save_record.return_value = (8,)
        values = {
            "session_id": 12, "sensor_id": "MAX30100", "recorded_at": STAMP,
            "timestamp_ms": 1000, "heart_rate_bpm": 72.5, "spo2_percent": 98,
            "valid": True, "heart_rate_valid": True, "spo2_valid": True,
            "signal_quality": "valid_prototype_estimate",
        }
        self.assertEqual(save_max30100_sensor_data(values), (8,))
        save_record.assert_called_once_with("max30100_sensor_data", values, session=None)
        invalid = dict(values, heart_rate_valid=False)
        with self.assertRaises(ValueError):
            save_max30100_sensor_data(invalid)
        fabricated_zero = dict(values, heart_rate_bpm=0.0)
        with self.assertRaises(ValueError):
            save_max30100_sensor_data(fabricated_zero)

    @patch("src.analytics.imu_workout_analytics.get_max30100_sensor_data")
    @patch("src.analytics.imu_workout_analytics.get_record_by_id")
    def test_decimal_database_heart_rate_is_supported(self, get_session, get_rows):
        get_session.return_value = {"session_id": 12, "athlete_id": 5}
        get_rows.return_value = [{
            "recorded_at": STAMP, "timestamp_ms": 1000,
            "heart_rate_bpm": Decimal("72.5"), "spo2_percent": 98,
            "heart_rate_valid": True, "spo2_valid": True,
        }]
        result = get_session_max30100_analysis(5, 12)
        self.assertEqual(result["latest_heart_rate"]["heart_rate_bpm"], 72.5)

    @patch("src.dashboard.app.max30100_measurement_figure", return_value=object())
    @patch("src.dashboard.app.get_session_max30100_analysis")
    def test_dashboard_renders_only_selected_session_max30100_series(self, get_analysis, make_figure):
        get_analysis.return_value = {
            "status": "available", "sample_count": 1,
            "valid_reading_count": 1, "invalid_reading_count": 0,
            "heart_rate_valid_count": 1, "spo2_valid_count": 1,
            "average_heart_rate_bpm": 72.5, "average_spo2_percent": 98.0,
            "minimum_heart_rate_bpm": 72.5, "maximum_heart_rate_bpm": 72.5,
            "latest_heart_rate": {"heart_rate_bpm": 72.5},
            "latest_spo2": {"spo2_percent": 98},
            "time_series": [{"session_id": 12}],
        }
        with patch("src.dashboard.app.st") as streamlit:
            all_columns = []
            def make_columns(count):
                columns = [Mock() for _ in range(count)]
                all_columns.extend(columns)
                return columns
            streamlit.columns.side_effect = make_columns
            dashboard_app._render_max30100_analysis(5, 12)
        get_analysis.assert_called_once_with(5, 12)
        self.assertEqual(sum(column.plotly_chart.call_count for column in all_columns), 2)
        self.assertEqual(make_figure.call_args_list[0].kwargs["session_id"], 12)
        self.assertEqual(streamlit.subheader.call_args.args[0], "MAX30100 Physiological Monitoring")

    @patch("src.dashboard.app._render_max30100_analysis")
    @patch("src.dashboard.app._render_biomechanical_intelligence")
    @patch("src.dashboard.app.movement_phase_figure", return_value=None)
    @patch("src.dashboard.app.shoulder_excursion_figure", return_value=None)
    @patch("src.dashboard.app.angle_measurement_figure", return_value=None)
    @patch("src.dashboard.app.get_session_analytics")
    @patch("src.dashboard.app.valid_session_selection", return_value=True)
    @patch("src.dashboard.app.scoped_sessions", return_value=[{"session_id": 25}])
    def test_session_details_passes_selected_session_to_max30100_section(
        self, scoped, valid, get_analytics, angle, shoulder, phase, render_bio, render_max
    ):
        get_analytics.return_value = {
            "session": {"session_id": 25, "exercise_name": "Other", "selected_arm": "right"},
            "repetition_count": 0,
            "rom": {"average": None, "minimum": None, "maximum": None},
            "repetition_duration_seconds": {"average": None},
            "elbow_angle_measurements": [], "shoulder_angle_measurements": [],
            "movement_phase_distribution": {}, "repetitions": [],
            "biomechanical_measurements": [],
        }
        with patch("src.dashboard.app.st") as streamlit:
            streamlit.selectbox.return_value = 25
            streamlit.columns.return_value = [Mock() for _ in range(4)]
            dashboard_app._render_session_details(5, [{"session_id": 25}])
        get_analytics.assert_called_once_with(5, 25)
        render_max.assert_called_once_with(5, 25)

    @patch("src.analytics.imu_workout_analytics.get_max30100_sensor_data")
    @patch("src.analytics.imu_workout_analytics.get_record_by_id")
    def test_partial_or_null_readings_are_invalid_but_valid_series_can_contribute(self, get_session, get_rows):
        get_session.return_value = {"session_id": 12, "athlete_id": 5}
        get_rows.return_value = [
            {"recorded_at": STAMP, "heart_rate_bpm": 80, "spo2_percent": 97,
             "valid": True, "heart_rate_valid": True, "spo2_valid": True},
            {"recorded_at": STAMP, "heart_rate_bpm": 85, "spo2_percent": None,
             "valid": False, "heart_rate_valid": True, "spo2_valid": False},
        ]
        result = get_session_max30100_analysis(5, 12)
        self.assertEqual(result["valid_reading_count"], 1)
        self.assertEqual(result["invalid_reading_count"], 1)
        self.assertEqual(result["heart_rate_valid_count"], 2)
        self.assertEqual(result["spo2_valid_count"], 1)
        self.assertEqual(result["average_heart_rate_bpm"], 82.5)
        self.assertEqual(result["minimum_heart_rate_bpm"], 80)
        self.assertEqual(result["maximum_heart_rate_bpm"], 85)

    @patch("src.analytics.imu_workout_analytics.get_max30100_sensor_data")
    @patch("src.analytics.imu_workout_analytics.get_record_by_id")
    def test_mysql_integer_boolean_case_183_records_88_valid_95_invalid(self, get_session, get_rows):
        """Reproduce the reflected MySQL TINYINT(1) values returned as 1/0."""
        get_session.return_value = {"session_id": 25, "athlete_id": 5}
        valid_rows = [
            {
                "session_id": 25,
                "recorded_at": STAMP.replace(second=index % 60),
                "timestamp_ms": 1000 + index * 1000,
                "heart_rate_bpm": 60 + index % 41,
                "spo2_percent": 95 + index % 6,
                "valid": 1,
                "heart_rate_valid": 1,
                "spo2_valid": 1,
                "signal_quality": "valid_prototype_estimate",
            }
            for index in range(88)
        ]
        invalid_rows = [
            {
                "session_id": 25,
                "recorded_at": STAMP,
                "timestamp_ms": 100000 + index * 1000,
                "heart_rate_bpm": None,
                "spo2_percent": None,
                "valid": 0,
                "heart_rate_valid": 0,
                "spo2_valid": 0,
                "signal_quality": "waiting_for_recent_beat",
            }
            for index in range(95)
        ]
        get_rows.return_value = valid_rows + invalid_rows

        result = get_session_max30100_analysis(5, 25)

        self.assertEqual(result["sample_count"], 183)
        self.assertEqual(result["valid_reading_count"], 88)
        self.assertEqual(result["invalid_reading_count"], 95)
        self.assertEqual(result["heart_rate_valid_count"], 88)
        self.assertEqual(result["spo2_valid_count"], 88)
        self.assertEqual(result["minimum_heart_rate_bpm"], 60)
        self.assertEqual(result["maximum_heart_rate_bpm"], 100)
        self.assertIsNotNone(result["average_heart_rate_bpm"])
        self.assertIsNotNone(result["average_spo2_percent"])
        self.assertEqual(sum(row["valid"] for row in result["time_series"]), 88)
        self.assertTrue(all(row["heart_rate_bpm"] is None for row in result["time_series"][88:]))
        self.assertTrue(all(row["spo2_percent"] is None for row in result["time_series"][88:]))
        get_rows.assert_called_once_with(
            {"session_id": 25}, limit=None, order_by="recorded_at", descending=False
        )

    def test_chart_filters_to_selected_session_and_valid_values(self):
        rows = [
            {"session_id": 12, "recorded_at": STAMP, "heart_rate_bpm": 70.0,
             "heart_rate_valid": True, "sensor_id": "MAX30100"},
            {"session_id": 13, "recorded_at": STAMP, "heart_rate_bpm": 99.0,
             "heart_rate_valid": True, "sensor_id": "MAX30100"},
            {"session_id": 12, "recorded_at": STAMP, "heart_rate_bpm": None,
             "heart_rate_valid": False, "sensor_id": "MAX30100"},
        ]
        figure = max30100_measurement_figure(rows, session_id=12, measurement="heart_rate_bpm")
        self.assertEqual(list(figure.data[0].y), [70.0])
        self.assertIsNone(max30100_measurement_figure([], session_id=12, measurement="spo2_percent"))


if __name__ == "__main__":
    unittest.main()
