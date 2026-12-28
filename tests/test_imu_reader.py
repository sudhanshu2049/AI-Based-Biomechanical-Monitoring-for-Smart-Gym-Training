"""Offline parser checks using examples matching the ESP32 firmware protocol."""

import unittest
from datetime import datetime, timedelta

from src.sensors.imu_reader import ElapsedClock, packet_to_record, parse_packet


BICEP_SAMPLE = (
    '{"type":"sample","sensor_position":"bicep","i2c_address":"0x68",'
    '"elapsed_ms":1240,"accel_g":{"x":0.01,"y":-0.02,"z":1.0},'
    '"gyro_dps":{"x":1.2,"y":-0.4,"z":0.0}}'
)
FOREARM_SAMPLE = (
    '{"type":"sample","sensor_position":"forearm","i2c_address":"0x69",'
    '"elapsed_ms":1240,"accel_g":{"x":0.0,"y":0.01,"z":0.99},'
    '"gyro_dps":{"x":0.7,"y":0.1,"z":-0.2}}'
)


class ImuReaderParserTests(unittest.TestCase):
    def test_optional_per_sensor_acquisition_timestamp_is_parsed_and_legacy_still_works(self):
        packet = parse_packet(BICEP_SAMPLE.replace('"elapsed_ms":1240,', '"elapsed_ms":1240,"acquired_at_us":987654,'))
        self.assertEqual(packet["acquired_at_us"], 987654)
        self.assertNotIn("acquired_at_us", parse_packet(BICEP_SAMPLE))
        malformed = BICEP_SAMPLE.replace('"elapsed_ms":1240,', '"elapsed_ms":1240,"acquired_at_us":-1,')
        with self.assertRaises(ValueError):
            parse_packet(malformed)

    def test_optional_sequence_number_is_parsed_and_legacy_packets_remain_valid(self):
        packet = parse_packet(BICEP_SAMPLE.replace('"elapsed_ms":1240,', '"elapsed_ms":1240,"sequence":42,'))
        self.assertEqual(packet["sequence"], 42)
        self.assertNotIn("sequence", parse_packet(BICEP_SAMPLE))

        for invalid in (True, -1, 1 << 32, 1.5):
            malformed = BICEP_SAMPLE.replace(
                '"elapsed_ms":1240,', f'"elapsed_ms":1240,"sequence":{str(invalid).lower()},'
            )
            with self.subTest(sequence=invalid), self.assertRaises(ValueError):
                parse_packet(malformed)

    def test_parses_both_sample_positions_and_maps_existing_columns(self):
        bicep = parse_packet(BICEP_SAMPLE)
        forearm = parse_packet(FOREARM_SAMPLE)
        self.assertEqual((bicep["sensor_position"], bicep["i2c_address"]), ("bicep", "0x68"))
        self.assertEqual((forearm["sensor_position"], forearm["i2c_address"]), ("forearm", "0x69"))

        recorded_at = datetime(2026, 1, 1, 12, 0, 0)
        row = packet_to_record(bicep, 17, recorded_at)
        self.assertEqual(
            set(row),
            {
                "session_id", "recorded_at", "sensor_position",
                "accelerometer_x", "accelerometer_y", "accelerometer_z",
                "gyroscope_x", "gyroscope_y", "gyroscope_z",
            },
        )
        self.assertEqual(row["session_id"], 17)
        self.assertEqual(row["sensor_position"], "bicep")
        self.assertEqual(row["accelerometer_z"], 1.0)
        self.assertEqual(row["gyroscope_y"], -0.4)

    def test_parses_and_maps_valid_max30100_packet(self):
        packet = parse_packet(
            '{"type":"max30100_sample","sensor_id":"MAX30100",'
            '"heart_rate_bpm":72.5,"spo2_percent":98,"timestamp_ms":1500,'
            '"valid":true,"heart_rate_valid":true,"spo2_valid":true,'
            '"signal_quality":"valid_prototype_estimate"}'
        )
        self.assertEqual(packet["sensor_id"], "MAX30100")
        row = packet_to_record(packet, 17, datetime(2026, 12, 23, 12, 0))
        self.assertEqual(row["session_id"], 17)
        self.assertEqual(row["timestamp_ms"], 1500)
        self.assertEqual(row["heart_rate_bpm"], 72.5)
        self.assertEqual(row["spo2_percent"], 98)

    def test_invalid_max30100_values_must_be_null_and_flags_consistent(self):
        packet = parse_packet(
            '{"type":"max30100_sample","sensor_id":"MAX30100",'
            '"heart_rate_bpm":null,"spo2_percent":null,"timestamp_ms":1500,'
            '"valid":false,"heart_rate_valid":false,"spo2_valid":false}'
        )
        self.assertIsNone(packet["heart_rate_bpm"])
        self.assertIsNone(packet["spo2_percent"])
        malformed = (
            '{"type":"max30100_sample","sensor_id":"MAX30100",'
            '"heart_rate_bpm":0,"spo2_percent":null,"timestamp_ms":1500,'
            '"valid":false,"heart_rate_valid":false,"spo2_valid":false}'
        )
        with self.assertRaises(ValueError):
            parse_packet(malformed)
        with self.assertRaises(ValueError):
            parse_packet(malformed.replace('"sensor_id":"MAX30100"', '"sensor_id":"MAX30105"'))

    def test_parses_address_status_messages(self):
        status = parse_packet(
            '{"type":"sensor_status","sensor_position":"forearm",'
            '"i2c_address":"0x69","detected":true,"elapsed_ms":1200}'
        )
        self.assertTrue(status["detected"])

    def test_rejects_address_position_mismatch(self):
        with self.assertRaises(ValueError):
            parse_packet(BICEP_SAMPLE.replace('"0x68"', '"0x69"'))

    def test_elapsed_clock_maps_time_and_handles_millis_wrap(self):
        clock = ElapsedClock()
        anchor = datetime(2026, 1, 1, 12, 0, 0)
        self.assertEqual(clock.to_datetime(1000, anchor), anchor)
        self.assertEqual(clock.to_datetime(1030, anchor), anchor + timedelta(milliseconds=30))

        wrapped = ElapsedClock()
        self.assertEqual(wrapped.to_datetime(0xFFFFFFFE, anchor), anchor)
        self.assertEqual(wrapped.to_datetime(2, anchor), anchor + timedelta(milliseconds=4))


if __name__ == "__main__":
    unittest.main()
