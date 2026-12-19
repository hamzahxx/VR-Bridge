"""Local-only PhoneVR Bridge receiver and in-memory telemetry hub."""

from __future__ import annotations

import hmac
import json
import logging
import math
import os
import struct
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response

PROTOCOL_VERSION = 1
CAMERA_MAGIC = b"PHVR"
CAMERA_HEADER = struct.Struct("!4sBH")
MAX_CAMERA_PACKET_BYTES = 5 * 1024 * 1024
MAX_METADATA_BYTES = 8192
MAX_JPEG_DIMENSION = 4096
TOKEN = os.environ.get("PHONEVR_PAIRING_TOKEN", "").strip()
LOG = logging.getLogger("phonevr")


class ProtocolError(ValueError):
    """An incoming message is malformed or outside the supported protocol."""


@dataclass(frozen=True)
class CameraPacket:
    metadata: dict[str, Any]
    jpeg: bytes


def _json_object(raw: bytes) -> dict[str, Any]:
    try:
        value = json.loads(raw, parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise ProtocolError("invalid JSON") from exc
    if not isinstance(value, dict):
        raise ProtocolError("message must be a JSON object")
    return value


def _positive_int(value: Any, name: str, *, allow_zero: bool = False) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < (0 if allow_zero else 1):
        raise ProtocolError(f"{name} must be an integer")
    return value


def _finite_vector(value: Any, keys: tuple[str, ...], name: str, limit: float = 1000.0) -> dict[str, float]:
    if not isinstance(value, dict) or any(key not in value for key in keys):
        raise ProtocolError(f"{name} must contain {', '.join(keys)}")
    result: dict[str, float] = {}
    for key in keys:
        component = value[key]
        if isinstance(component, bool) or not isinstance(component, (int, float)) or not math.isfinite(component):
            raise ProtocolError(f"{name}.{key} must be finite")
        if abs(component) > limit:
            raise ProtocolError(f"{name}.{key} is outside the accepted range")
        result[key] = float(component)
    return result


def parse_camera_packet(packet: bytes) -> CameraPacket:
    if not isinstance(packet, bytes) or len(packet) < CAMERA_HEADER.size + 1:
        raise ProtocolError("camera packet is too short")
    if len(packet) > MAX_CAMERA_PACKET_BYTES:
        raise ProtocolError("camera packet exceeds the size limit")
    magic, version, metadata_size = CAMERA_HEADER.unpack_from(packet)
    if magic != CAMERA_MAGIC:
        raise ProtocolError("invalid camera packet magic")
    if version != PROTOCOL_VERSION:
        raise ProtocolError("unsupported camera protocol version")
    if metadata_size < 2 or metadata_size > MAX_METADATA_BYTES:
        raise ProtocolError("invalid camera metadata length")
    metadata_end = CAMERA_HEADER.size + metadata_size
    if metadata_end >= len(packet):
        raise ProtocolError("camera packet has no JPEG payload")
    metadata = _json_object(packet[CAMERA_HEADER.size:metadata_end])
    version = metadata.get("protocol_version")
    if isinstance(version, bool) or version != PROTOCOL_VERSION or metadata.get("type") != "camera":
        raise ProtocolError("camera metadata version or type is invalid")
    _positive_int(metadata.get("sequence"), "sequence", allow_zero=True)
    _positive_int(metadata.get("timestamp_ns"), "timestamp_ns", allow_zero=True)
    width = _positive_int(metadata.get("width"), "width")
    height = _positive_int(metadata.get("height"), "height")
    if width > MAX_JPEG_DIMENSION or height > MAX_JPEG_DIMENSION:
        raise ProtocolError("camera dimensions exceed the limit")
    if metadata.get("encoding") != "jpeg":
        raise ProtocolError("camera encoding must be jpeg")
    jpeg = packet[metadata_end:]
    if not jpeg.startswith(b"\xff\xd8") or not jpeg.endswith(b"\xff\xd9"):
        raise ProtocolError("invalid JPEG payload")
    return CameraPacket(metadata=metadata, jpeg=jpeg)


def parse_imu_message(raw: bytes | str) -> dict[str, Any]:
    if isinstance(raw, str):
        raw = raw.encode("utf-8")
    if len(raw) > 16 * 1024:
        raise ProtocolError("IMU message exceeds the size limit")
    value = _json_object(raw)
    version = value.get("protocol_version")
    if isinstance(version, bool) or version != PROTOCOL_VERSION:
        raise ProtocolError("unsupported IMU protocol version")
    kind = value.get("type")
    if kind not in {"accelerometer", "gyroscope", "device_motion"}:
        raise ProtocolError("unknown IMU sample type")
    _positive_int(value.get("timestamp_ns"), "timestamp_ns", allow_zero=True)
    if kind == "accelerometer":
        _finite_vector(value.get("acceleration_g"), ("x", "y", "z"), "acceleration_g", 100.0)
    elif kind == "gyroscope":
        _finite_vector(value.get("rotation_rate_rad_s"), ("x", "y", "z"), "rotation_rate_rad_s", 1000.0)
    else:
        _finite_vector(value.get("gravity_g"), ("x", "y", "z"), "gravity_g", 100.0)
        _finite_vector(value.get("user_acceleration_g"), ("x", "y", "z"), "user_acceleration_g", 100.0)
        quaternion = _finite_vector(value.get("attitude_quaternion_xyzw"), ("x", "y", "z", "w"), "attitude_quaternion_xyzw", 2.0)
        norm = math.sqrt(sum(component * component for component in quaternion.values()))
        if not 0.95 <= norm <= 1.05:
            raise ProtocolError("attitude quaternion must be normalized")
    return value


class TelemetryHub:
    """Bounded rolling state; frames and samples remain in memory only."""

    def __init__(self) -> None:
        self.connections: dict[str, bool] = {"camera": False, "imu": False}
        self.latest_jpeg: bytes | None = None
        self.latest_dimensions = (0, 0)
        self.camera_times: deque[float] = deque(maxlen=300)
        self.sensor_times: dict[str, deque[tuple[int, float]]] = defaultdict(lambda: deque(maxlen=600))
        self.samples: dict[str, deque[dict[str, Any]]] = defaultdict(lambda: deque(maxlen=1200))
        self.byte_times: deque[tuple[float, int]] = deque(maxlen=2048)
        self.last_sequence: int | None = None
        self.dropped_frames = 0
        self.out_of_order_frames = 0
        self.camera_frames = 0

    def begin_camera_session(self) -> None:
        self.last_sequence = None

    def accept_frame(self, frame: CameraPacket, image: np.ndarray, received_at: float) -> None:
        sequence = frame.metadata["sequence"]
        if self.last_sequence is not None:
            if sequence > self.last_sequence + 1:
                self.dropped_frames += sequence - self.last_sequence - 1
            elif sequence <= self.last_sequence:
                self.out_of_order_frames += 1
        if self.last_sequence is None or sequence > self.last_sequence:
            self.last_sequence = sequence
        self.latest_jpeg = frame.jpeg
        self.latest_dimensions = (int(image.shape[1]), int(image.shape[0]))
        self.camera_times.append(received_at)
        self.camera_frames += 1
        self.byte_times.append((received_at, len(frame.jpeg)))

    def accept_sample(self, sample: dict[str, Any], received_at: float, size: int) -> None:
        kind = sample["type"]
        self.samples[kind].append({**sample, "received_at": received_at})
        self.sensor_times[kind].append((sample["timestamp_ns"], received_at))
        self.byte_times.append((received_at, size))

    @staticmethod
    def _rate(points: deque[float] | deque[tuple[int, float]]) -> float:
        if len(points) < 2:
            return 0.0
        first, last = points[0], points[-1]
        first_time = first[0] / 1_000_000_000 if isinstance(first, tuple) else first
        last_time = last[0] / 1_000_000_000 if isinstance(last, tuple) else last
        span = float(last_time) - float(first_time)
        return (len(points) - 1) / span if span > 0 else 0.0

    def status(self) -> dict[str, Any]:
        now = time.monotonic()
        camera_points = deque((stamp for stamp in self.camera_times if now - stamp <= 2.0), maxlen=300)
        recent_bytes = [(stamp, size) for stamp, size in self.byte_times if now - stamp <= 5.0]
        bytes_recent = sum(size for _, size in recent_bytes)
        throughput_window = min(5.0, max(now - recent_bytes[0][0], 0.1)) if recent_bytes else 5.0
        sensor_rates: dict[str, float] = {}
        sensor_latest: dict[str, dict[str, Any] | None] = {}
        for kind in ("accelerometer", "gyroscope", "device_motion"):
            points = deque((point for point in self.sensor_times[kind] if now - point[1] <= 2.0), maxlen=600)
            sensor_rates[kind] = round(self._rate(points), 1)
            sensor_latest[kind] = self.samples[kind][-1] if self.samples[kind] else None
        if len(camera_points) > 1:
            camera_fps = (len(camera_points) - 1) / max(camera_points[-1] - camera_points[0], 0.001)
        else:
            camera_fps = 0.0
        return {
            "protocol_version": PROTOCOL_VERSION,
            "pairing_configured": len(TOKEN) >= 8,
            "connections": dict(self.connections),
            "camera": {
                "fps": round(camera_fps, 1),
                "frames_received": self.camera_frames,
                "last_sequence": self.last_sequence,
                "dropped_frames": self.dropped_frames,
                "out_of_order_frames": self.out_of_order_frames,
                "width": self.latest_dimensions[0],
                "height": self.latest_dimensions[1],
            },
            "sensor_hz": sensor_rates,
            "latest_samples": sensor_latest,
            "network_mbps_5s": round(bytes_recent * 8 / (throughput_window * 1_000_000), 3),
            "rolling_buffer_samples": {kind: len(values) for kind, values in self.samples.items()},
        }


hub = TelemetryHub()
app = FastAPI(title="PhoneVR Bridge Receiver", version="1.0.0")


@app.on_event("startup")
async def require_pairing_token() -> None:
    if len(TOKEN) < 8:
        LOG.warning("Pairing is not configured; dashboard is available, but device connections are disabled. Set PHONEVR_PAIRING_TOKEN and restart the receiver.")


def _authorized(websocket: WebSocket) -> bool:
    supplied = websocket.headers.get("authorization", "")
    if not supplied.startswith("Bearer ") or len(TOKEN) < 8:
        return False
    return hmac.compare_digest(supplied[7:], TOKEN)


@app.get("/")
async def dashboard() -> FileResponse:
    return FileResponse(Path(__file__).with_name("dashboard.html"))


@app.get("/api/status")
async def status() -> JSONResponse:
    return JSONResponse(hub.status(), headers={"Cache-Control": "no-store"})


@app.get("/api/frame.jpg")
async def latest_frame() -> Response:
    if hub.latest_jpeg is None:
        return Response(status_code=204, headers={"Cache-Control": "no-store"})
    return Response(content=hub.latest_jpeg, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


async def _reject(websocket: WebSocket) -> None:
    await websocket.close(code=1008, reason="Invalid pairing token")


@app.websocket("/ws/camera")
async def camera_socket(websocket: WebSocket) -> None:
    if not _authorized(websocket):
        await _reject(websocket)
        return
    await websocket.accept()
    hub.begin_camera_session()
    hub.connections["camera"] = True
    await websocket.send_json({"protocol_version": PROTOCOL_VERSION, "type": "status", "status": "connected"})
    LOG.info("Camera websocket connected")
    try:
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                break
            data = message.get("bytes")
            if data is None:
                await websocket.send_json({"type": "error", "message": "camera expects binary packets"})
                continue
            try:
                frame = parse_camera_packet(data)
                encoded = np.frombuffer(frame.jpeg, dtype=np.uint8)
                image = cv2.imdecode(encoded, cv2.IMREAD_COLOR)
                if image is None or image.shape[1] != frame.metadata["width"] or image.shape[0] != frame.metadata["height"]:
                    raise ProtocolError("JPEG decode failed or dimensions do not match metadata")
                hub.accept_frame(frame, image, time.monotonic())
            except ProtocolError as exc:
                LOG.warning("Rejected camera packet: %s", exc)
                await websocket.send_json({"type": "error", "message": str(exc)})
    except WebSocketDisconnect:
        pass
    finally:
        hub.connections["camera"] = False
        LOG.info("Camera websocket disconnected")


@app.websocket("/ws/imu")
async def imu_socket(websocket: WebSocket) -> None:
    if not _authorized(websocket):
        await _reject(websocket)
        return
    await websocket.accept()
    hub.connections["imu"] = True
    await websocket.send_json({"protocol_version": PROTOCOL_VERSION, "type": "status", "status": "connected"})
    LOG.info("IMU websocket connected")
    try:
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                break
            raw = message.get("text")
            if raw is None:
                await websocket.send_json({"type": "error", "message": "IMU expects JSON text messages"})
                continue
            try:
                encoded = raw.encode("utf-8")
                sample = parse_imu_message(encoded)
                hub.accept_sample(sample, time.monotonic(), len(encoded))
            except ProtocolError as exc:
                LOG.warning("Rejected IMU sample: %s", exc)
                await websocket.send_json({"type": "error", "message": str(exc)})
    except WebSocketDisconnect:
        pass
    finally:
        hub.connections["imu"] = False
        LOG.info("IMU websocket disconnected")
