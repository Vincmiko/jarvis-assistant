package com.jarvis.assistant.data

enum class JarvisConnectionState {
    OFFLINE,
    STANDBY,
    CONNECTING,
    ONLINE,
    SPEAKING,
    ACTING,
    ERROR
}

data class TranscriptEntry(
    val id: String,
    val speaker: String, // "YOU" or "J.A.R.V.I.S."
    val text: String,
    val timestampMs: Long = System.currentTimeMillis()
)

data class ToolLogEntry(
    val id: String,
    val toolName: String,
    val summary: String,
    val ok: Boolean,
    val timestampMs: Long = System.currentTimeMillis()
)
