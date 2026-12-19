import AVFoundation
import Combine
import Foundation

@MainActor
final class BridgeModel: ObservableObject {
    @Published var host = ""
    @Published var port = "8765"
    @Published var pairingToken = ""
    @Published var jpegQuality = 0.72
    @Published private(set) var isStreaming = false
    @Published private(set) var cameraConnected = false
    @Published private(set) var imuConnected = false
    @Published private(set) var cameraState = "Disconnected"
    @Published private(set) var imuState = "Disconnected"
    @Published private(set) var cameraFPS = 0.0
    @Published private(set) var imuSampling = "Waiting for sensor samples"
    @Published private(set) var errorMessage = ""
    @Published private(set) var previewSession: AVCaptureSession?

    private var cameraSocket: BridgeSocket?
    private var imuSocket: BridgeSocket?
    private var camera: CameraStreamer?
    private var motion: MotionStreamer?
    private var connectionID: UUID?
    private var frameTimes: [Date] = []
    private var sampleTimes: [String: [Date]] = [:]

    func connect() {
        guard !isStreaming else { return }
        let address = host.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !address.isEmpty, let portNumber = Int(port), (1...65535).contains(portNumber) else {
            errorMessage = "Enter a valid PC address and port (1–65535)."
            return
        }
        let token = pairingToken.trimmingCharacters(in: .whitespacesAndNewlines)
        guard token.count >= 8 else {
            errorMessage = "Pairing token must contain at least 8 characters."
            return
        }
        guard let cameraURL = URL(string: "ws://\(address):\(portNumber)/ws/camera"),
              let imuURL = URL(string: "ws://\(address):\(portNumber)/ws/imu") else {
            errorMessage = "The PC address is not a valid network address."
            return
        }

        errorMessage = ""
        let connectionID = UUID()
        self.connectionID = connectionID
        isStreaming = true
        cameraState = "Connecting"
        imuState = "Connecting"
        frameTimes.removeAll()
        sampleTimes.removeAll()

        let cameraSocket = BridgeSocket()
        let imuSocket = BridgeSocket()
        self.cameraSocket = cameraSocket
        self.imuSocket = imuSocket
        let cameraStreamer = CameraStreamer(socket: cameraSocket, quality: jpegQuality)
        let motionStreamer = MotionStreamer(socket: imuSocket)
        self.camera = cameraStreamer
        self.motion = motionStreamer
        previewSession = cameraStreamer.session

        cameraStreamer.onFrameSent = { [weak self] in self?.recordFrame() }
        cameraStreamer.onError = { [weak self] message in self?.showError(message) }
        motionStreamer.onSample = { [weak self] type in self?.recordSample(type) }
        motionStreamer.onError = { [weak self] message in self?.showError(message) }

        Task {
            await cameraSocket.start(url: cameraURL, token: token) { [weak self] connected, message in
                Task { @MainActor in
                    self?.cameraConnected = connected
                    self?.cameraState = message
                }
            }
            await imuSocket.start(url: imuURL, token: token) { [weak self] connected, message in
                Task { @MainActor in
                    self?.imuConnected = connected
                    self?.imuState = message
                }
            }
            do {
                try await cameraStreamer.start()
                guard self.connectionID == connectionID else {
                    cameraStreamer.stop()
                    return
                }
                motionStreamer.start()
            } catch {
                await cameraSocket.stop()
                await imuSocket.stop()
                guard self.connectionID == connectionID else { return }
                self.connectionID = nil
                isStreaming = false
                previewSession = nil
                cameraState = "Disconnected"
                imuState = "Disconnected"
                showError(error.localizedDescription)
            }
        }
    }

    func disconnect() {
        connectionID = nil
        isStreaming = false
        camera?.stop()
        motion?.stop()
        camera = nil
        motion = nil
        previewSession = nil
        cameraConnected = false
        imuConnected = false
        cameraState = "Disconnected"
        imuState = "Disconnected"
        let cameraSocket = cameraSocket
        let imuSocket = imuSocket
        self.cameraSocket = nil
        self.imuSocket = nil
        Task {
            await cameraSocket?.stop()
            await imuSocket?.stop()
        }
    }

    private func recordFrame() {
        let now = Date()
        frameTimes.append(now)
        frameTimes.removeAll { now.timeIntervalSince($0) > 1.2 }
        cameraFPS = frameTimes.count > 1 ? Double(frameTimes.count - 1) / max(now.timeIntervalSince(frameTimes[0]), 0.001) : 0
    }

    private func recordSample(_ type: String) {
        let now = Date()
        sampleTimes[type, default: []].append(now)
        sampleTimes[type]?.removeAll { now.timeIntervalSince($0) > 1.2 }
        let rate: (String) -> Int = { key in self.sampleTimes[key]?.count ?? 0 }
        imuSampling = "Accel \(rate("accelerometer")) Hz  ·  Gyro \(rate("gyroscope")) Hz  ·  Motion \(rate("device_motion")) Hz"
    }

    private func showError(_ message: String) {
        errorMessage = message
    }
}
