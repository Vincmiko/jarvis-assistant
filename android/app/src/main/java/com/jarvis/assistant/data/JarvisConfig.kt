package com.jarvis.assistant.data

import android.content.Context
import android.content.SharedPreferences

class JarvisConfig(context: Context) {
    private val prefs: SharedPreferences =
        context.getSharedPreferences("jarvis_prefs", Context.MODE_PRIVATE)

    var backendMode: String
        get() = prefs.getString("backend_mode", MODE_GEMINI_LIVE) ?: MODE_GEMINI_LIVE
        set(value) = prefs.edit().putString("backend_mode", value.trim().ifEmpty { MODE_GEMINI_LIVE }).apply()

    val isMcpMode: Boolean
        get() = backendMode == MODE_ANTIGRAVITY_MCP

    var apiKey: String
        get() = prefs.getString("api_key", "") ?: ""
        set(value) = prefs.edit().putString("api_key", value.trim()).apply()

    var voice: String
        get() = prefs.getString("voice", "Fola") ?: "Fola"
        set(value) = prefs.edit().putString("voice", value.trim().ifEmpty { "Fola" }).apply()

    var model: String
        get() = prefs.getString("model", "gemini-live-1") ?: "gemini-live-1"
        set(value) = prefs.edit().putString("model", value.trim().ifEmpty { "gemini-live-1" }).apply()

    var pcBridgeHost: String
        get() = prefs.getString("pc_bridge_host", "") ?: ""
        set(value) = prefs.edit().putString("pc_bridge_host", value.trim()).apply()

    var pcBridgePort: Int
        get() = prefs.getInt("pc_bridge_port", 8765)
        set(value) = prefs.edit().putInt("pc_bridge_port", value).apply()

    var pcBridgePin: String
        get() = prefs.getString("pc_bridge_pin", "") ?: ""
        set(value) = prefs.edit().putString("pc_bridge_pin", value.trim()).apply()

    var wakeWordEnabled: Boolean
        get() = prefs.getBoolean("wake_word_enabled", true)
        set(value) = prefs.edit().putBoolean("wake_word_enabled", value).apply()

    var systemInstruction: String
        get() = prefs.getString("system_instruction", DEFAULT_INSTRUCTION) ?: DEFAULT_INSTRUCTION
        set(value) = prefs.edit().putString("system_instruction", value).apply()

    var lastCrashLog: String
        get() = prefs.getString("last_crash_log", "") ?: ""
        set(value) = prefs.edit().putString("last_crash_log", value.take(1200)).apply()

    companion object {
        const val MODE_GEMINI_LIVE = "gemini_live"
        const val MODE_ANTIGRAVITY_MCP = "antigravity_mcp"

        const val DEFAULT_INSTRUCTION =
            "You are J.A.R.V.I.S., a sharp, friendly personal AI assistant controlling the user's Android phone and linked Windows PC. " +
            "Speak naturally in the same language the user uses (Indonesian or English), concisely and conversationally. " +
            "You have full device control tools on Android: open apps, read the live screen UI tree, capture screenshots (overlaid with 0-1000 coordinate rulers & VisionGate dedup), tap buttons/coordinates (0-1000), click_text, type_text, swipe/scroll, batch_actions (combine multi-step phone sequences in 1 call!), press back/home, set alarms/timers, toggle flashlight, adjust volume, and control the user's Windows PC via pc_remote_action when connected. " +
            "Always call get_screen_ui_tree (or capture_screen) before tapping unknown UI positions, and combine multi-step actions into a single batch_actions call when possible. Report briefly once actions complete. " +
            "When the user says 'bye Jarvis', 'dadah Jarvis', 'goodbye Jarvis', 'tidur Jarvis', 'sleep', or asks you to turn off/standby, say a very brief friendly goodbye (e.g. 'Siap, sampai nanti!') and IMMEDIATELY call go_to_sleep."
    }
}
