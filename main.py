"""PhoneVR Bridge receiver entry point and offline dashboard snapshot."""

import argparse
import json
import tempfile
import time
from pathlib import Path

import cv2
import numpy as np
import uvicorn

from receiver import CAMERA_HEADER, CAMERA_MAGIC, PROTOCOL_VERSION, TelemetryHub, parse_camera_packet, parse_imu_message


WIDTH = 1440
HEIGHT = 900
BACKGROUND = (24, 16, 10)
PANEL = (39, 27, 17)
BORDER = (72, 54, 38)
TEXT = (236, 226, 215)
MUTED = (150, 131, 111)
BLUE = (255, 184, 97)


def _label(image: np.ndarray, text: str, position: tuple[int, int], *, color: tuple[int, int, int] = TEXT, scale: float = 0.55) -> None:
    cv2.putText(image, text, position, cv2.FONT_HERSHEY_SIMPLEX, scale, color, 1, cv2.LINE_AA)


def _panel(image: np.ndarray, box: tuple[int, int, int, int], title: str) -> None:
    x, y, width, height = box
    cv2.rectangle(image, (x, y), (x + width, y + height), PANEL, -1)
    cv2.rectangle(image, (x, y), (x + width, y + height), BORDER, 1)
    _label(image, title, (x + 18, y + 28), color=MUTED, scale=0.46)


def write_dashboard_snapshot(path: Path) -> None:
    """Render a waiting-state preview without opening a socket or saving camera data."""
    image = np.full((HEIGHT, WIDTH, 3), BACKGROUND, dtype=np.uint8)
    _label(image, "PHONEVR / BRIDGE", (32, 48), scale=0.82)
    _label(image, "LOCAL STREAM MONITOR  |  PROTOCOL V1", (33, 75), color=MUTED, scale=0.43)
    cv2.line(image, (30, 96), (WIDTH - 30, 96), BORDER, 1)
    cv2.circle(image, (1190, 52), 6, MUTED, -1, cv2.LINE_AA)
    _label(image, "WAITING FOR DEVICE", (1206, 57), color=MUTED, scale=0.43)

    _panel(image, (30, 122, 865, 720), "CAMERA PREVIEW")
    preview_top = 164
    preview_bottom = 712
    cv2.rectangle(image, (50, preview_top), (875, preview_bottom), (10, 8, 5), -1)
    for x in range(75, 860, 64):
        cv2.line(image, (x, preview_top), (x, preview_bottom), (24, 20, 15), 1)
    for y in range(preview_top + 24, preview_bottom, 48):
        cv2.line(image, (50, y), (875, y), (24, 20, 15), 1)
    cv2.circle(image, (462, 435), 24, (57, 48, 39), 1, cv2.LINE_AA)
    cv2.line(image, (430, 435), (494, 435), (57, 48, 39), 1, cv2.LINE_AA)
    cv2.line(image, (462, 403), (462, 467), (57, 48, 39), 1, cv2.LINE_AA)
    _label(image, "WAITING FOR JPEG FRAMES", (359, 441), color=MUTED, scale=0.45)

    metric_x = [50, 330, 610]
    for x, title, value in zip(metric_x, ("ACTUAL FPS", "FRAME DROPS", "NETWORK"), ("0.0", "0", "0.000 Mb/s")):
        cv2.rectangle(image, (x, 735), (x + 265, 807), (31, 22, 14), -1)
        cv2.rectangle(image, (x, 735), (x + 265, 807), BORDER, 1)
        _label(image, title, (x + 12, 757), color=MUTED, scale=0.36)
        _label(image, value, (x + 12, 789), scale=0.62)
    _label(image, "No frame received  |  frames 0  |  sequence -", (51, 828), color=MUTED, scale=0.39)

    _panel(image, (920, 122, 490, 180), "CONNECTIONS")
    _label(image, "CAMERA SOCKET", (944, 197), color=MUTED, scale=0.45)
    _label(image, "DISCONNECTED", (1251, 197), color=MUTED, scale=0.42)
    cv2.line(image, (944, 216), (1385, 216), BORDER, 1)
    _label(image, "IMU SOCKET", (944, 256), color=MUTED, scale=0.45)
    _label(image, "DISCONNECTED", (1251, 256), color=MUTED, scale=0.42)

    _panel(image, (920, 324, 490, 518), "SENSOR TELEMETRY")
    sections = (("ACCELEROMETER", "0.0 Hz", 405), ("GYROSCOPE", "0.0 Hz", 548), ("DEVICE MOTION", "0.0 Hz", 691))
    for title, rate, y in sections:
        _label(image, title, (944, y), color=MUTED, scale=0.42)
        _label(image, rate, (1310, y), color=BLUE, scale=0.42)
        _label(image, "Waiting for samples", (944, y + 35), scale=0.46)
        if y < 691:
            cv2.line(image, (944, y + 64), (1385, y + 64), BORDER, 1)
    _label(image, "Preview only - no live device connected", (32, 879), color=MUTED, scale=0.36)

    path.parent.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(str(path), image):
        raise OSError(f"Could not write dashboard screenshot to {path}")


def run_self_test(output: Path) -> bool:
    """Exercise the local input, decode, telemetry, and dashboard paths without hardware."""
    hub = TelemetryHub()
    steps: list[dict[str, object]] = []

    sensor_ok = False
    sensor_detail = "sensor test did not complete"
    try:
        received_at = time.monotonic()
        for index in range(100):
            sample = {
                "protocol_version": PROTOCOL_VERSION,
                "type": "accelerometer",
                "timestamp_ns": 10_000_000_000 + index * 10_000_000,
                "acceleration_g": {"x": 0.0, "y": 0.0, "z": 1.0},
            }
            raw = json.dumps(sample, separators=(",", ":")).encode("utf-8")
            validated = parse_imu_message(raw)
            hub.accept_sample(validated, received_at + index * 0.01, len(raw))
        status = hub.status()
        sensor_count = len(hub.samples["accelerometer"])
        measured_rate = status["sensor_hz"]["accelerometer"]
        sensor_ok = sensor_count == 100 and 95.0 <= measured_rate <= 105.0
        sensor_detail = f"validated {sensor_count} timestamped samples; rolling rate {measured_rate:.1f} Hz (synthetic)"
    except (KeyError, OSError, ValueError, TypeError) as error:
        sensor_detail = f"sensor path failed: {error}"
    steps.append({"step": "move", "passed": sensor_ok, "detail": sensor_detail})

    camera_ok = False
    camera_detail = "camera test did not complete"
    try:
        source = np.zeros((480, 640, 3), dtype=np.uint8)
        source[:] = (28, 90, 160)
        encoded, jpeg_array = cv2.imencode(".jpg", source, [cv2.IMWRITE_JPEG_QUALITY, 72])
        if not encoded:
            raise ValueError("synthetic JPEG encoding failed")
        metadata = {
            "protocol_version": PROTOCOL_VERSION,
            "type": "camera",
            "sequence": 0,
            "timestamp_ns": int(time.monotonic() * 1_000_000_000),
            "width": 640,
            "height": 480,
            "encoding": "jpeg",
            "quality": 0.72,
        }
        metadata_bytes = json.dumps(metadata, separators=(",", ":")).encode("utf-8")
        packet = CAMERA_HEADER.pack(CAMERA_MAGIC, PROTOCOL_VERSION, len(metadata_bytes)) + metadata_bytes + jpeg_array.tobytes()
        frame = parse_camera_packet(packet)
        decoded = cv2.imdecode(np.frombuffer(frame.jpeg, dtype=np.uint8), cv2.IMREAD_COLOR)
        if decoded is None or decoded.shape[:2] != (480, 640):
            raise ValueError("decoded JPEG dimensions did not match")
        hub.begin_camera_session()
        hub.accept_frame(frame, decoded, time.monotonic())
        camera_ok = hub.camera_frames == 1 and hub.last_sequence == 0
        camera_detail = "decoded a synthetic 640x480 JPEG and tracked frame sequence 0"
    except (KeyError, OSError, ValueError, TypeError) as error:
        camera_detail = f"camera path failed: {error}"
    steps.append({"step": "act", "passed": camera_ok, "detail": camera_detail})

    dashboard_ok = False
    dashboard_detail = "dashboard test did not complete"
    try:
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as temporary_directory:
            preview = Path(temporary_directory) / "dashboard.png"
            write_dashboard_snapshot(preview)
            rendered = cv2.imread(str(preview))
            html = Path(__file__).with_name("dashboard.html").read_text(encoding="utf-8")
            dashboard_ok = (
                rendered is not None
                and rendered.shape == (HEIGHT, WIDTH, 3)
                and float(rendered.var()) > 0.0
                and "ACTUAL FPS" in html
                and "SENSOR TELEMETRY" in html
            )
            dashboard_detail = "dashboard FPS/sensor panels and nonblank 1440x900 PNG verified"
    except (OSError, ValueError) as error:
        dashboard_detail = f"dashboard path failed: {error}"
    steps.append({"step": "hud", "passed": dashboard_ok, "detail": dashboard_detail})

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps({"version": 1, "steps": steps}, indent=2) + "\n", encoding="utf-8")
    return all(step["passed"] for step in steps)


def main() -> None:
    parser = argparse.ArgumentParser(description="PhoneVR Bridge PC receiver")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--screenshot", type=Path, help="write an offline dashboard preview PNG and exit")
    mode.add_argument("--self-test", type=Path, help="exercise local protocol and dashboard paths, write a JSON report, and exit")
    args = parser.parse_args()
    if args.screenshot is not None:
        write_dashboard_snapshot(args.screenshot)
        return
    if args.self_test is not None:
        if not run_self_test(args.self_test):
            raise SystemExit(1)
        return
    uvicorn.run("receiver:app", host="0.0.0.0", port=8765, reload=False, log_level="info")


if __name__ == "__main__":
    main()
