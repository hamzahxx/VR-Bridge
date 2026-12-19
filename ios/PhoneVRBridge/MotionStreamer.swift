import CoreMotion
import Foundation

final class MotionStreamer {
    private let manager = CMMotionManager()
    private let callbackQueue: OperationQueue = {
        let queue = OperationQueue()
        queue.name = "phonevr.motion.samples"
        queue.maxConcurrentOperationCount = 1
        queue.qualityOfService = .userInitiated
        return queue
    }()
    private let socket: BridgeSocket
    private var continuation: AsyncStream<Data>.Continuation?
    private var sender: Task<Void, Never>?
    var onSample: ((String) -> Void)?
    var onError: ((String) -> Void)?

    init(socket: BridgeSocket) {
        self.socket = socket
    }

    func start() {
        let stream = AsyncStream<Data>(bufferingPolicy: .bufferingNewest(256)) { continuation in
            self.continuation = continuation
        }
        sender = Task {
            for await message in stream {
                await socket.send(message)
            }
        }
        guard manager.isAccelerometerAvailable, manager.isGyroAvailable, manager.isDeviceMotionAvailable else {
            DispatchQueue.main.async { self.onError?("Required motion sensors are unavailable.") }
            return
        }

        manager.accelerometerUpdateInterval = 1.0 / 100.0
        manager.gyroUpdateInterval = 1.0 / 100.0
        manager.deviceMotionUpdateInterval = 1.0 / 60.0
        manager.startAccelerometerUpdates(to: callbackQueue) { [weak self] data, error in
            guard let self else { return }
            if let error { self.report(error); return }
            guard let data else { return }
            self.emit(type: "accelerometer", timestamp: data.timestamp, fields: [
                "acceleration_g": ["x": data.acceleration.x, "y": data.acceleration.y, "z": data.acceleration.z]
            ])
        }
        manager.startGyroUpdates(to: callbackQueue) { [weak self] data, error in
            guard let self else { return }
            if let error { self.report(error); return }
            guard let data else { return }
            self.emit(type: "gyroscope", timestamp: data.timestamp, fields: [
                "rotation_rate_rad_s": ["x": data.rotationRate.x, "y": data.rotationRate.y, "z": data.rotationRate.z]
            ])
        }
        manager.startDeviceMotionUpdates(using: .xArbitraryZVertical, to: callbackQueue) { [weak self] data, error in
            guard let self else { return }
            if let error { self.report(error); return }
            guard let data else { return }
            let attitude = data.attitude.quaternion
            self.emit(type: "device_motion", timestamp: data.timestamp, fields: [
                "gravity_g": ["x": data.gravity.x, "y": data.gravity.y, "z": data.gravity.z],
                "user_acceleration_g": ["x": data.userAcceleration.x, "y": data.userAcceleration.y, "z": data.userAcceleration.z],
                "attitude_quaternion_xyzw": ["x": attitude.x, "y": attitude.y, "z": attitude.z, "w": attitude.w]
            ])
        }
    }

    func stop() {
        manager.stopAccelerometerUpdates()
        manager.stopGyroUpdates()
        manager.stopDeviceMotionUpdates()
        continuation?.finish()
        continuation = nil
        sender?.cancel()
        sender = nil
        callbackQueue.cancelAllOperations()
    }

    private func emit(type: String, timestamp: TimeInterval, fields: [String: Any]) {
        var message: [String: Any] = [
            "protocol_version": 1,
            "type": type,
            "timestamp_ns": Int64(timestamp * 1_000_000_000)
        ]
        fields.forEach { message[$0.key] = $0.value }
        do {
            let data = try JSONSerialization.data(withJSONObject: message, options: [.sortedKeys])
            continuation?.yield(data)
            DispatchQueue.main.async { self.onSample?(type) }
        } catch {
            report(error)
        }
    }

    private func report(_ error: Error) {
        DispatchQueue.main.async { self.onError?(error.localizedDescription) }
    }
}
