import AVFoundation
import CoreGraphics
import CoreImage
import Foundation
import ImageIO

final class CameraStreamer: NSObject, AVCaptureVideoDataOutputSampleBufferDelegate {
    let session = AVCaptureSession()
    private let sessionQueue = DispatchQueue(label: "phonevr.camera.session")
    private let outputQueue = DispatchQueue(label: "phonevr.camera.output")
    private let encodingQueue = DispatchQueue(label: "phonevr.camera.jpeg", qos: .userInitiated)
    private let encodeLock = NSLock()
    private let ciContext = CIContext()
    private let socket: BridgeSocket
    private var encoding = false
    private var sequence: UInt64 = 0
    private let quality: Double
    var onFrameSent: (() -> Void)?
    var onError: ((String) -> Void)?

    init(socket: BridgeSocket, quality: Double) {
        self.socket = socket
        self.quality = min(max(quality, 0.3), 0.95)
        super.init()
    }

    func start() async throws {
        let authorized: Bool
        switch AVCaptureDevice.authorizationStatus(for: .video) {
        case .authorized:
            authorized = true
        case .notDetermined:
            authorized = await AVCaptureDevice.requestAccess(for: .video)
        default:
            authorized = false
        }
        guard authorized else {
            throw NSError(domain: "PhoneVR.Camera", code: 1, userInfo: [NSLocalizedDescriptionKey: "Camera permission is required. Enable Camera access in Settings."])
        }

        try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Void, Error>) in
            sessionQueue.async {
                do {
                    self.session.beginConfiguration()
                    self.session.sessionPreset = .vga640x480
                    guard let device = AVCaptureDevice.default(.builtInWideAngleCamera, for: .video, position: .back) else {
                        throw NSError(domain: "PhoneVR.Camera", code: 2, userInfo: [NSLocalizedDescriptionKey: "Rear wide-angle camera is unavailable."])
                    }
                    let input = try AVCaptureDeviceInput(device: device)
                    guard self.session.canAddInput(input) else {
                        throw NSError(domain: "PhoneVR.Camera", code: 3, userInfo: [NSLocalizedDescriptionKey: "Could not add the camera input."])
                    }
                    self.session.addInput(input)
                    try device.lockForConfiguration()
                    if device.activeFormat.videoSupportedFrameRateRanges.contains(where: { $0.minFrameRate <= 15 && $0.maxFrameRate >= 15 }) {
                        device.activeVideoMinFrameDuration = CMTime(value: 1, timescale: 15)
                        device.activeVideoMaxFrameDuration = CMTime(value: 1, timescale: 15)
                    }
                    device.unlockForConfiguration()

                    let output = AVCaptureVideoDataOutput()
                    output.videoSettings = [kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA]
                    output.alwaysDiscardsLateVideoFrames = true
                    output.setSampleBufferDelegate(self, queue: self.outputQueue)
                    guard self.session.canAddOutput(output) else {
                        throw NSError(domain: "PhoneVR.Camera", code: 4, userInfo: [NSLocalizedDescriptionKey: "Could not add the camera frame output."])
                    }
                    self.session.addOutput(output)
                    self.session.commitConfiguration()
                    self.session.startRunning()
                    continuation.resume()
                } catch {
                    self.session.commitConfiguration()
                    continuation.resume(throwing: error)
                }
            }
        }
    }

    func stop() {
        sessionQueue.async {
            if self.session.isRunning { self.session.stopRunning() }
        }
    }

    func captureOutput(_ output: AVCaptureOutput, didOutput sampleBuffer: CMSampleBuffer, from connection: AVCaptureConnection) {
        encodeLock.lock()
        if encoding {
            encodeLock.unlock()
            return
        }
        encoding = true
        encodeLock.unlock()

        guard let pixelBuffer = CMSampleBufferGetImageBuffer(sampleBuffer) else {
            finishEncoding(error: "Camera supplied an empty frame.")
            return
        }
        let timestamp = Int64(ProcessInfo.processInfo.systemUptime * 1_000_000_000)
        let frameSequence = sequence
        sequence &+= 1
        let width = CVPixelBufferGetWidth(pixelBuffer)
        let height = CVPixelBufferGetHeight(pixelBuffer)

        encodingQueue.async {
            let image = CIImage(cvPixelBuffer: pixelBuffer)
            guard let jpeg = self.ciContext.jpegRepresentation(
                of: image,
                colorSpace: CGColorSpaceCreateDeviceRGB(),
                options: [.lossyCompressionQuality: self.quality]
            ) else {
                self.finishEncoding(error: "JPEG encoding failed.")
                return
            }
            do {
                let metadata: [String: Any] = [
                    "protocol_version": 1,
                    "type": "camera",
                    "sequence": frameSequence,
                    "timestamp_ns": timestamp,
                    "width": width,
                    "height": height,
                    "encoding": "jpeg",
                    "quality": self.quality
                ]
                let metadataData = try JSONSerialization.data(withJSONObject: metadata, options: [.sortedKeys])
                guard metadataData.count <= Int(UInt16.max) else { throw NSError(domain: "PhoneVR.Camera", code: 5, userInfo: [NSLocalizedDescriptionKey: "Frame metadata is too large."]) }
                var packet = Data([0x50, 0x48, 0x56, 0x52, 1, UInt8((metadataData.count >> 8) & 0xff), UInt8(metadataData.count & 0xff)])
                packet.append(metadataData)
                packet.append(jpeg)
                Task {
                    let sent = await self.socket.send(packet)
                    if sent { DispatchQueue.main.async { self.onFrameSent?() } }
                    self.clearEncoding()
                }
            } catch {
                self.finishEncoding(error: error.localizedDescription)
            }
        }
    }

    private func finishEncoding(error: String) {
        clearEncoding()
        DispatchQueue.main.async { self.onError?(error) }
    }

    private func clearEncoding() {
        encodeLock.lock()
        encoding = false
        encodeLock.unlock()
    }
}
