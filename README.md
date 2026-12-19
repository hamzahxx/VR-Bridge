# PhoneVR Bridge Phase 1

PhoneVR Bridge streams rear-camera JPEG frames and CoreMotion measurements from an iPhone to a Windows PC over the same local Wi-Fi network. The receiver keeps telemetry in bounded memory, shows a live preview, reports sampling/throughput/drop statistics, and writes no camera frames to disk. The app does not contact external servers.

## Windows receiver

Requires Python 3.12 or newer. From PowerShell in this folder:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
$env:PHONEVR_PAIRING_TOKEN = "choose-a-private-token-at-least-8-characters"
python main.py
```

The receiver binds to `0.0.0.0:8765` so an iPhone on the LAN can reach it. If Windows Firewall prompts, allow Python on **Private networks only**. Find the PC's Wi-Fi IPv4 address with `ipconfig`; open `http://<PC-IP>:8765/` on the PC or another device on that LAN to view the dashboard. Keep both devices on the same non-guest network; disable guest/client isolation if enabled. Port `8765` can be changed in `main.py`.

Set the same pairing token in the iPhone app. If no valid `PHONEVR_PAIRING_TOKEN` is configured, the dashboard still starts and explains the missing setup, but WebSocket connections remain disabled until you set the token and restart. Use a unique token on a trusted LAN; this Phase 1 protocol uses plain `ws://` and is not encrypted, so do not expose the port to the internet or an untrusted network.

Run protocol tests with:

```powershell
python -m unittest -v
```

Run the synthetic receiver smoke test and write its report, or generate an offline dashboard preview, with:

```powershell
python main.py --self-test shots\self-test.json
python main.py --screenshot shots\receiver-preview.png
```

The self-test exercises parser, decode, telemetry-buffer and dashboard-render paths using generated samples; it does not replace the iPhone/Wi-Fi endurance demonstration.

## iOS app

Requires macOS with Xcode 15 or newer and an iOS 16+ target. Open `ios/PhoneVRBridge.xcodeproj`, choose the `PhoneVRBridge` scheme, set your Apple development team under Signing & Capabilities, and run on the iPhone. The first connection asks for local network permission; camera and motion access are requested for their respective streams. Enter the PC's LAN IPv4 address, port `8765`, and the pairing token, then tap **Connect**. Use **Disconnect** to stop both streams.

The app sends frames only while active in the foreground. Camera quality is adjustable in the app. A single-frame camera encode/send gate drops incoming frames while busy; the sensor producer uses a newest-first buffer capped at 256 messages. The receiver retains only the latest JPEG, bounded rolling sensor samples, and rolling counters.

## Troubleshooting

- **No connection:** confirm the PC IP address, port, shared Wi-Fi, firewall permission, receiver process, and matching token. The two WebSockets connect independently, so check both dashboard indicators.
- **Pairing rejected:** set `PHONEVR_PAIRING_TOKEN` before starting `python main.py`; use the identical value in the app.
- **No camera preview:** allow Camera access in iOS Settings and reconnect. Keep the app in the foreground.
- **No motion data:** allow Motion & Fitness access in iOS Settings and reconnect; verify the iPhone motion sensors are available.
- **No frames or low rates:** close other camera users, keep the phone near the access point, and lower JPEG quality if Wi-Fi bandwidth is constrained.

## Project contents

- `ios/PhoneVRBridge.xcodeproj`: native SwiftUI iOS app.
- `main.py`, `receiver.py`: FastAPI/Uvicorn receiver and bounded telemetry hub.
- `dashboard.html`: local camera and sensor monitor.
- `PROTOCOL.md`: versioned wire format and sensor conventions.
- `test_protocol.py`, `test_snapshot.py`: protocol parsing/validation and dashboard-output tests.
