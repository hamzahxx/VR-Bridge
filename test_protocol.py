"""Focused validation tests for the PhoneVR Bridge wire protocol."""

import json
import struct
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from receiver import CAMERA_HEADER, CAMERA_MAGIC, ProtocolError, TelemetryHub, dashboard, parse_camera_packet, parse_imu_message, require_pairing_token, status


def camera_packet(metadata: dict, jpeg: bytes = b"\xff\xd8test\xff\xd9") -> bytes:
    encoded = json.dumps(metadata, separators=(",", ":")).encode("utf-8")
    return CAMERA_HEADER.pack(CAMERA_MAGIC, 1, len(encoded)) + encoded + jpeg


class StartupTests(unittest.IsolatedAsyncioTestCase):
    async def test_missing_pairing_token_warns_without_blocking_startup(self) -> None:
        with patch("receiver.TOKEN", ""), self.assertLogs("phonevr", level="WARNING") as logs:
            await require_pairing_token()
        self.assertIn("dashboard is available", logs.output[0])

    async def test_dashboard_and_status_start_without_pairing_configuration(self) -> None:
        with patch("receiver.TOKEN", ""), self.assertLogs("phonevr", level="WARNING"):
            await require_pairing_token()
            response = await dashboard()
            status_response = await status()
        self.assertTrue(Path(response.path).is_file())
        self.assertIn("pairing-warning", Path(response.path).read_text(encoding="utf-8"))
        self.assertFalse(json.loads(status_response.body)["pairing_configured"])


class CameraProtocolTests(unittest.TestCase):
    def setUp(self) -> None:
        self.metadata = {
            "protocol_version": 1,
            "type": "camera",
            "sequence": 7,
            "timestamp_ns": 123456789,
            "width": 640,
            "height": 480,
            "encoding": "jpeg",
        }

    def test_valid_camera_packet_preserves_metadata_and_jpeg(self) -> None:
        jpeg = b"\xff\xd8frame\xff\xd9"
        parsed = parse_camera_packet(camera_packet(self.metadata, jpeg))
        self.assertEqual(parsed.metadata["sequence"], 7)
        self.assertEqual(parsed.jpeg, jpeg)

    def test_rejects_bad_version_dimensions_and_jpeg(self) -> None:
        bad_version = {**self.metadata, "protocol_version": 2}
        with self.assertRaises(ProtocolError):
            parse_camera_packet(camera_packet(bad_version))
        bad_dimensions = {**self.metadata, "width": 100000}
        with self.assertRaises(ProtocolError):
            parse_camera_packet(camera_packet(bad_dimensions))
        with self.assertRaises(ProtocolError):
            parse_camera_packet(camera_packet(self.metadata, b"not-jpeg"))

    def test_camera_sequence_restarts_cleanly_after_reconnection(self) -> None:
        hub = TelemetryHub()
        image = np.zeros((480, 640, 3), dtype=np.uint8)
        first = parse_camera_packet(camera_packet({**self.metadata, "sequence": 50}))
        hub.accept_frame(first, image, time.monotonic())
        hub.begin_camera_session()
        restarted = parse_camera_packet(camera_packet({**self.metadata, "sequence": 0}))
        hub.accept_frame(restarted, image, time.monotonic())
        self.assertEqual(hub.last_sequence, 0)
        self.assertEqual(hub.dropped_frames, 0)
        self.assertEqual(hub.out_of_order_frames, 0)

    def test_rejects_truncated_header(self) -> None:
        with self.assertRaises(ProtocolError):
            parse_camera_packet(struct.pack("!4sBH", CAMERA_MAGIC, 1, 200))


class IMUProtocolTests(unittest.TestCase):
    def test_accepts_gyroscope_sample_and_preserves_timestamp(self) -> None:
        sample = {
            "protocol_version": 1,
            "type": "gyroscope",
            "timestamp_ns": 9_876_543,
            "rotation_rate_rad_s": {"x": 0.1, "y": -0.2, "z": 0.3},
        }
        parsed = parse_imu_message(json.dumps(sample))
        self.assertEqual(parsed["timestamp_ns"], sample["timestamp_ns"])

    def test_sensor_frequency_uses_preserved_nanosecond_timestamps(self) -> None:
        import time

        hub = TelemetryHub()
        received_at = time.monotonic()
        base = {"protocol_version": 1, "type": "accelerometer", "acceleration_g": {"x": 0, "y": 0, "z": 1}}
        hub.accept_sample({**base, "timestamp_ns": 1_000_000_000}, received_at, 20)
        hub.accept_sample({**base, "timestamp_ns": 1_010_000_000}, received_at + 0.01, 20)
        self.assertEqual(hub.status()["sensor_hz"]["accelerometer"], 100.0)

    def test_rejects_unknown_type_nonfinite_values_and_bad_quaternion(self) -> None:
        unknown = {"protocol_version": 1, "type": "position", "timestamp_ns": 1}
        with self.assertRaises(ProtocolError):
            parse_imu_message(json.dumps(unknown))
        invalid_accel = {
            "protocol_version": 1,
            "type": "accelerometer",
            "timestamp_ns": 1,
            "acceleration_g": {"x": float("nan"), "y": 0, "z": 0},
        }
        with self.assertRaises(ProtocolError):
            parse_imu_message(json.dumps(invalid_accel))
        invalid_motion = {
            "protocol_version": 1,
            "type": "device_motion",
            "timestamp_ns": 1,
            "gravity_g": {"x": 0, "y": 0, "z": -1},
            "user_acceleration_g": {"x": 0, "y": 0, "z": 0},
            "attitude_quaternion_xyzw": {"x": 0, "y": 0, "z": 0, "w": 0},
        }
        with self.assertRaises(ProtocolError):
            parse_imu_message(json.dumps(invalid_motion))


if __name__ == "__main__":
    unittest.main()
