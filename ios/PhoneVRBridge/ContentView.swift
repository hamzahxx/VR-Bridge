import AVFoundation
import SwiftUI
import UIKit

struct ContentView: View {
    @EnvironmentObject private var model: BridgeModel

    var body: some View {
        NavigationView {
            ScrollView {
                VStack(alignment: .leading, spacing: 18) {
                    connectionForm
                    cameraPanel
                    statusPanel
                    if !model.errorMessage.isEmpty {
                        Label(model.errorMessage, systemImage: "exclamationmark.triangle.fill")
                            .font(.footnote)
                            .foregroundColor(.orange)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .padding(12)
                            .background(Color.orange.opacity(0.10), in: RoundedRectangle(cornerRadius: 9))
                    }
                    Text("Camera and motion data are sent only to the configured PC on your local network.")
                        .font(.caption2)
                        .foregroundColor(.secondary)
                        .padding(.top, 2)
                }
                .padding()
            }
            .background(Color(red: 0.035, green: 0.055, blue: 0.08))
            .navigationTitle("PhoneVR Bridge")
            .navigationBarTitleDisplayMode(.inline)
        }
        .tint(.cyan)
    }

    private var connectionForm: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("PC RECEIVER").font(.caption.weight(.semibold)).tracking(1.2).foregroundColor(.secondary)
            HStack(spacing: 10) {
                TextField("PC IP address", text: $model.host)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .keyboardType(.numbersAndPunctuation)
                    .textFieldStyle(.roundedBorder)
                    .disabled(model.isStreaming)
                TextField("Port", text: $model.port)
                    .keyboardType(.numberPad)
                    .textFieldStyle(.roundedBorder)
                    .frame(width: 82)
                    .disabled(model.isStreaming)
            }
            SecureField("Pairing token", text: $model.pairingToken)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
                .textFieldStyle(.roundedBorder)
                .disabled(model.isStreaming)
            Button(action: model.isStreaming ? model.disconnect : model.connect) {
                HStack {
                    Image(systemName: model.isStreaming ? "stop.fill" : "dot.radiowaves.left.and.right")
                    Text(model.isStreaming ? "Disconnect" : "Connect")
                }
                .font(.headline)
                .frame(maxWidth: .infinity)
                .padding(.vertical, 11)
            }
            .buttonStyle(.borderedProminent)
        }
        .padding(15)
        .background(Color.white.opacity(0.055), in: RoundedRectangle(cornerRadius: 12))
    }

    private var cameraPanel: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text("REAR CAMERA").font(.caption.weight(.semibold)).tracking(1.2).foregroundColor(.secondary)
                Spacer()
                connectionBadge(connected: model.cameraConnected, title: model.cameraConnected ? "LIVE" : model.cameraState.uppercased())
            }
            ZStack {
                RoundedRectangle(cornerRadius: 9).fill(Color.black)
                if let session = model.previewSession {
                    CameraPreview(session: session)
                        .clipShape(RoundedRectangle(cornerRadius: 9))
                } else {
                    VStack(spacing: 8) {
                        Image(systemName: "camera.fill").font(.title2)
                        Text("640 × 480 · 15 FPS").font(.caption.monospaced())
                    }
                    .foregroundColor(.gray)
                }
            }
            .aspectRatio(4.0 / 3.0, contentMode: .fit)
            HStack {
                Text("JPEG QUALITY").font(.caption2.monospaced()).foregroundColor(.secondary)
                Slider(value: $model.jpegQuality, in: 0.3...0.95, step: 0.05)
                    .disabled(model.isStreaming)
                Text(String(format: "%d%%", Int(model.jpegQuality * 100))).font(.caption.monospaced()).frame(width: 42, alignment: .trailing)
            }
            HStack {
                Label(String(format: "%.1f FPS", model.cameraFPS), systemImage: "speedometer")
                Spacer()
                Text("640 × 480 · 15 FPS").foregroundColor(.secondary)
            }
            .font(.caption.monospaced())
        }
        .padding(15)
        .background(Color.white.opacity(0.055), in: RoundedRectangle(cornerRadius: 12))
    }

    private var statusPanel: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("STREAM STATUS").font(.caption.weight(.semibold)).tracking(1.2).foregroundColor(.secondary)
            HStack {
                connectionBadge(connected: model.cameraConnected, title: "CAMERA")
                connectionBadge(connected: model.imuConnected, title: "IMU")
            }
            Text(model.imuSampling)
                .font(.caption.monospaced())
                .foregroundColor(.primary)
                .fixedSize(horizontal: false, vertical: true)
        }
        .padding(15)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.white.opacity(0.055), in: RoundedRectangle(cornerRadius: 12))
    }

    private func connectionBadge(connected: Bool, title: String) -> some View {
        HStack(spacing: 6) {
            Circle().fill(connected ? Color.green : Color.gray).frame(width: 7, height: 7)
            Text(title).lineLimit(1).minimumScaleFactor(0.75)
        }
        .font(.caption2.weight(.semibold).monospaced())
        .foregroundColor(connected ? .green : .secondary)
        .padding(.horizontal, 8)
        .padding(.vertical, 5)
        .background((connected ? Color.green : Color.gray).opacity(0.10), in: Capsule())
    }
}

private struct CameraPreview: UIViewRepresentable {
    let session: AVCaptureSession

    func makeUIView(context: Context) -> PreviewLayerView {
        let view = PreviewLayerView()
        view.previewLayer.videoGravity = .resizeAspect
        view.previewLayer.session = session
        return view
    }

    func updateUIView(_ uiView: PreviewLayerView, context: Context) {
        if uiView.previewLayer.session !== session {
            uiView.previewLayer.session = session
        }
    }
}

private final class PreviewLayerView: UIView {
    override class var layerClass: AnyClass { AVCaptureVideoPreviewLayer.self }
    var previewLayer: AVCaptureVideoPreviewLayer { layer as! AVCaptureVideoPreviewLayer }
}
