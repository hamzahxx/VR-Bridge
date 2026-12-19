# PhoneVR Bridge wire protocol

Protocol version 1 uses two independent WebSocket connections to the receiver. Both use a `Bearer <token>` HTTP Authorization header, where the token matches `PHONEVR_PAIRING_TOKEN` configured on the receiver. The receiver accepts only authenticated connections. The protocol is local-network-only and currently uses unencrypted `ws://`.

## Camera: `/ws/camera`

Each binary WebSocket message contains one frame, bounded to 5 MiB:

| Offset | Size | Meaning |
|---|---:|---|
| 0 | 4 bytes | ASCII `PHVR` magic |
| 4 | 1 byte | Protocol version (`1`) |
| 5 | 2 bytes | Metadata JSON byte length, unsigned big-endian |
| 7 | length above | UTF-8 JSON metadata |
| following | remainder | JPEG bytes |

Metadata fields: `protocol_version` (integer), `type` (`camera`), `sequence` (zero-based integer, wraps only with a new app session), `timestamp_ns` (capture uptime in nanoseconds), `width`, `height`, `encoding` (`jpeg`), and `quality` (0.0–1.0). The default capture format is 640×480 at 15 FPS; JPEG quality can be adjusted in the iPhone app. The PC validates metadata and JPEG boundaries, decodes through OpenCV, and counts sequence gaps and out-of-order frames. Stale camera frames are dropped instead of queued.

## IMU: `/ws/imu`

Each WebSocket text message is one UTF-8 JSON sample. All include `protocol_version: 1`, `timestamp_ns`, and `type`:

- `accelerometer`: `acceleration_g: {x,y,z}` from CoreMotion at a requested 100 Hz.
- `gyroscope`: `rotation_rate_rad_s: {x,y,z}` at a requested 100 Hz.
- `device_motion`: `gravity_g`, `user_acceleration_g`, and `attitude_quaternion_xyzw: {x,y,z,w}` at a requested 60 Hz.

The timestamp is the original CoreMotion uptime timestamp converted from seconds to integer nanoseconds; it is not wall-clock time and is preserved by the receiver. The receiver validates finite values and normalized quaternion magnitude, and keeps at most 1,200 samples per type in memory. Frequencies are calculated from the source timestamps over a rolling two-second window.

## Coordinate conventions and units

Raw accelerometer values, gravity, and user acceleration are in units of standard gravity (`g`); gyroscope angular velocity is in radians per second. Vectors are CoreMotion device-coordinate values in Apple's right-handed convention: +X points toward the device's right edge, +Y toward its top edge, and +Z out through the display. They are not transformed into a world-position estimate. Device motion uses the `.xArbitraryZVertical` reference frame: reference +Z is vertical and heading about that axis is arbitrary (not compass north). The attitude quaternion is emitted in **x, y, z, w** order and describes device attitude in that reference frame. No position or 6DoF estimate is computed.

## Bounds and monitoring

The iOS camera permits only one JPEG encode/network send in flight; late frames are discarded. IMU messages use a bounded newest-first 256-item stream buffer, dropping stale pending samples under sustained backpressure. The receiver retains only the latest JPEG, 600 timestamp points per sensor, at most 1,200 sensor records per type, and bounded byte-rate history. It reports camera FPS, last sequence, detected gaps/out-of-order frames, per-sensor Hz, socket states, frame dimensions, and approximate recent throughput. JPEG frames are not written to disk.
