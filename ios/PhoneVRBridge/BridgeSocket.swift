import Foundation

actor BridgeSocket {
    private var request: URLRequest?
    private var socket: URLSessionWebSocketTask?
    private var reconnectTask: Task<Void, Never>?
    private var stateHandler: (@Sendable (Bool, String) -> Void)?

    func start(url: URL, token: String, stateHandler: @escaping @Sendable (Bool, String) -> Void) {
        guard reconnectTask == nil else { return }
        var request = URLRequest(url: url)
        request.timeoutInterval = 10
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        self.request = request
        self.stateHandler = stateHandler
        reconnectTask = Task { await maintainConnection() }
    }

    func stop() {
        reconnectTask?.cancel()
        reconnectTask = nil
        socket?.cancel(with: .goingAway, reason: nil)
        socket = nil
        stateHandler?(false, "Disconnected")
    }

    func send(_ data: Data) async -> Bool {
        guard let socket else {
            stateHandler?(false, "Waiting for receiver")
            return false
        }
        do {
            try await socket.send(.data(data))
            return true
        } catch {
            stateHandler?(false, "Send failed: \(error.localizedDescription)")
        }
        return false
    }

    private func maintainConnection() async {
        while !Task.isCancelled, let request {
            let current = URLSession.shared.webSocketTask(with: request)
            socket = current
            current.resume()
            do {
                _ = try await current.receive()
                stateHandler?(true, "Connected")
                while !Task.isCancelled {
                    _ = try await current.receive()
                }
            } catch {
                if !Task.isCancelled {
                    stateHandler?(false, "Reconnecting: \(error.localizedDescription)")
                }
            }
            current.cancel(with: .goingAway, reason: nil)
            if socket === current { socket = nil }
            if !Task.isCancelled {
                try? await Task.sleep(for: .seconds(1))
            }
        }
    }
}
