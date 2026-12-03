import Foundation
import SwiftData

enum ThoughtStatus: String, Codable {
    case queued = "queued"
    case sending = "sending"
    case sent = "sent"
    case failed = "failed"
    /// Permanently refused by the server (4xx). Never auto-retried — a rejected
    /// thought at the head of the queue must not block FIFO flushes forever.
    case rejected = "rejected"
}

extension ThoughtStatus {
    /// The outcome of one HTTP reply. 401/403 refuse this DEVICE's credential,
    /// not the thought, so it stays retryable for after re-enrollment; any other
    /// 4xx refuses the payload itself and is never retried.
    static func after(httpStatus code: Int, data: Data? = nil, captureID: UUID? = nil) -> ThoughtStatus {
        switch code {
        case 200...299:
            guard let captureID, let data, data.count <= 65536,
                  let receipt = try? JSONDecoder().decode(CaptureAcceptance.self, from: data),
                  receipt.capture_id == captureID.uuidString.lowercased(),
                  receipt.status == "accepted",
                  !receipt.call_id.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
                return .failed
            }
            return .sent
        case 401, 403: return .failed
        case 400...499: return .rejected
        default: return .failed
        }
    }
}

private struct CaptureAcceptance: Decodable {
    let capture_id: String
    let status: String
    let call_id: String
}

enum SyncTrigger: String, Codable {
    case captureIntent = "Capture Intent"
    case flushIntent = "Flush Intent"
    case backgroundTask = "Background Task"
    case appBecameActive = "App Opened"
    case networkRestored = "Network Restored"
    case manualRetry = "Manual Retry"
    case pullToRefresh = "Pull to Refresh"
    case composeButton = "Compose Button"
    case backgroundWake = "Background Wake"
    case shareExtension = "Share Sheet"
    case deepLink = "Deep Link"
    case enrollment = "Enrollment"
    /// A value written by a newer build. Decoding must never fail: an unknown
    /// raw value in the shared store would otherwise crash every launch.
    case unknown = "Unknown"

    init(from decoder: Decoder) throws {
        let raw = try decoder.singleValueContainer().decode(String.self)
        self = SyncTrigger(rawValue: raw) ?? .unknown
    }

    var codeName: String {
        switch self {
        case .captureIntent: "CaptureThoughtIntent.perform()"
        case .flushIntent: "ReceptQueueIntent.perform()"
        case .backgroundTask: "handleBackgroundTask()"
        case .appBecameActive: "applicationDidBecomeActive()"
        case .networkRestored: "pathUpdateHandler()"
        case .composeButton: "ComposeView.send()"
        case .manualRetry: "manualRetry"
        case .pullToRefresh: "pullToRefresh"
        case .backgroundWake: "backgroundSession.uploadTask()"
        case .shareExtension: "ShareCapture.capture()"
        case .deepLink: "DeepLink.recept"
        case .enrollment: "SyncManager.connectionChanged()"
        case .unknown: "?"
        }
    }
}

@Model
final class Thought {
    var id: UUID
    var text: String
    var createdAt: Date
    var sentAt: Date?
    var status: ThoughtStatus
    var retryCount: Int
    var lastError: String?
    var sentVia: SyncTrigger?
    var lockedUntil: Date?
    /// Where the capture came from (app, a named shortcut, a hotkey, an agent).
    /// Free-form, chosen by the caller; forwarded to Synapse as `source`.
    var source: String?

    /// Stable submission identity survives background retries and store reloads.
    /// `source` is only sent when the caller stamped one.
    var uploadPayload: [String: String] {
        var payload = ["raw_text": text, "capture_id": id.uuidString.lowercased()]
        if let source, !source.isEmpty { payload["source"] = source }
        return payload
    }

    init(text: String, source: String? = nil) {
        self.id = UUID()
        self.text = text
        self.source = source
        self.createdAt = Date()
        self.sentAt = nil
        self.status = .queued
        self.retryCount = 0
        self.lastError = nil
        self.sentVia = nil
        self.lockedUntil = nil
    }
}

@Model
final class SyncLogEntry {
    var id: UUID
    var timestamp: Date
    var message: String
    var trigger: SyncTrigger

    init(timestamp: Date, message: String, trigger: SyncTrigger) {
        self.id = UUID()
        self.timestamp = timestamp
        self.message = message
        self.trigger = trigger
    }
}
