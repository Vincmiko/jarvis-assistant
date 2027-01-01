package com.jarvis.assistant.control

import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.hardware.camera2.CameraManager
import android.media.AudioManager
import android.net.Uri
import android.os.BatteryManager
import android.os.Build
import android.provider.AlarmClock
import android.provider.MediaStore
import android.provider.Settings
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * Executes J.A.R.V.I.S. tool calls on the Android device (Accessibility + OS APIs)
 * and forwards Windows commands across the LAN Bridge when linked.
 */
class AndroidActionExecutor(
    private val context: Context,
    private val onSendVideoFrame: (String) -> Unit,
    private val onPcRemoteAction: suspend (String, JSONObject) -> JSONObject,
    private val onSleepRequested: () -> Unit = {},
) {
    @Volatile
    var emergencyStopped: Boolean = false

    fun buildFunctionDeclarations(): JSONArray {
        val arr = JSONArray()
        fun addTool(name: String, desc: String, props: JSONObject = JSONObject(), required: List<String> = emptyList()) {
            val schema = JSONObject()
                .put("type", "OBJECT")
                .put("properties", props)
            if (required.isNotEmpty()) {
                schema.put("required", JSONArray(required))
            }
            arr.put(
                JSONObject()
                    .put("name", name)
                    .put("description", desc)
                    .put("parameters", schema)
            )
        }

        fun strProp(desc: String) = JSONObject().put("type", "STRING").put("description", desc)
        fun numProp(desc: String) = JSONObject().put("type", "NUMBER").put("description", desc)
        fun intProp(desc: String) = JSONObject().put("type", "INTEGER").put("description", desc)
        fun boolProp(desc: String) = JSONObject().put("type", "BOOLEAN").put("description", desc)

        addTool(
            "get_screen_ui_tree",
            "Read the live UI elements (text, labels, clickable/editable buttons, and normalized 0-1000 cx/cy coordinates) on the currently open Android app."
        )
        addTool(
            "capture_screen",
            "Take a screenshot of the Android screen (Android 11+) overlaid with 0-1000 coordinate rulers and VisionGate dedup, streaming it to Gemini Vision.",
            JSONObject().put("force_full", boolProp("Set true to bypass VisionGate unchanged-screen dedup"))
        )
        addTool(
            "batch_actions",
            "Execute a sequence of Android actions in ONE tool call (faster multi-step UI automation). Supported step actions: open_app, open_url, click_text, tap, type_text, swipe, press_global_action, wait, adjust_volume, toggle_flashlight.",
            JSONObject().put(
                "steps_json",
                strProp("JSON array of step objects, e.g. '[{\"action\":\"open_app\",\"app_name\":\"WhatsApp\"},{\"action\":\"wait\",\"ms\":900},{\"action\":\"click_text\",\"text\":\"Search\"}]'")
            ),
            listOf("steps_json")
        )
        addTool(
            "tap",
            "Tap on the Android screen at normalized 0-1000 coordinates (x left-to-right, y top-to-bottom).",
            JSONObject()
                .put("x", numProp("Horizontal coordinate 0..1000"))
                .put("y", numProp("Vertical coordinate 0..1000"))
                .put("long_press", boolProp("Set true for long press")),
            listOf("x", "y")
        )
        addTool(
            "click_text",
            "Find and click a button or text label currently visible on the Android screen.",
            JSONObject().put("text", strProp("Visible text or content description to click")),
            listOf("text")
        )
        addTool(
            "type_text",
            "Type text into the currently focused or first editable input field on Android.",
            JSONObject()
                .put("text", strProp("Text to enter"))
                .put("clear_first", boolProp("Replace existing field text if true")),
            listOf("text")
        )
        addTool(
            "swipe",
            "Swipe or scroll across the Android screen using normalized 0-1000 coordinates or a direction (up, down, left, right).",
            JSONObject()
                .put("direction", strProp("Shortcut direction: up, down, left, right"))
                .put("x1", numProp("Optional start x 0..1000"))
                .put("y1", numProp("Optional start y 0..1000"))
                .put("x2", numProp("Optional end x 0..1000"))
                .put("y2", numProp("Optional end y 0..1000"))
        )
        addTool(
            "press_global_action",
            "Trigger an Android system navigation action: HOME, BACK, RECENTS, NOTIFICATIONS, QUICK_SETTINGS, LOCK_SCREEN, TAKE_SCREENSHOT.",
            JSONObject().put("action", strProp("One of HOME, BACK, RECENTS, NOTIFICATIONS, QUICK_SETTINGS, LOCK_SCREEN, TAKE_SCREENSHOT")),
            listOf("action")
        )
        addTool(
            "open_app",
            "Open an installed Android app by name (e.g. WhatsApp, YouTube, Instagram, Chrome, Spotify, Maps, Camera, Settings).",
            JSONObject().put("app_name", strProp("App name to launch")),
            listOf("app_name")
        )
        addTool(
            "open_url",
            "Open a website URL in the Android browser.",
            JSONObject().put("url", strProp("Website URL")),
            listOf("url")
        )
        addTool(
            "set_alarm",
            "Set an alarm on the Android phone.",
            JSONObject()
                .put("hour", intProp("Hour 0-23"))
                .put("minute", intProp("Minute 0-59"))
                .put("label", strProp("Alarm label")),
            listOf("hour", "minute")
        )
        addTool(
            "set_timer",
            "Start a countdown timer on the Android phone.",
            JSONObject()
                .put("seconds", intProp("Duration in seconds"))
                .put("label", strProp("Timer label")),
            listOf("seconds")
        )
        addTool(
            "adjust_volume",
            "Adjust Android media volume (up, down, mute).",
            JSONObject().put("direction", strProp("One of up, down, mute")),
            listOf("direction")
        )
        addTool(
            "toggle_flashlight",
            "Turn the Android rear camera flashlight on or off.",
            JSONObject().put("on", boolProp("true to turn on, false to turn off")),
            listOf("on")
        )
        addTool(
            "get_device_status",
            "Get Android battery level, charging state, current local time, and Accessibility status."
        )
        addTool(
            "pc_remote_action",
            "Control the user's Windows PC over the Jarvis LAN Bridge! Supported PC actions: open_app, open_url, find_ui_elements, click_text, ocr_screen, batch_actions, mouse_click, mouse_move, mouse_scroll, keyboard_type, keyboard_hotkey, keyboard_press, list_windows, focus_window, run_command, media_control, get_system_info, file_list, file_read, file_write, remember_note, recall_notes.",
            JSONObject()
                .put("action", strProp("Windows PC tool name"))
                .put("params_json", strProp("JSON string of arguments for the PC tool, e.g. '{\"app_name\":\"vscode\"}'")),
            listOf("action")
        )
        addTool(
            "go_to_sleep",
            "Disconnect the active Gemini Live session and return J.A.R.V.I.S. to zero-quota Wake Word Standby mode until the user calls 'Jarvis' again. Call this when the user says 'bye Jarvis', 'dadah Jarvis', 'tidur', 'sleep', or asks to turn off.",
            JSONObject().put("reason", strProp("Optional farewell note"))
        )
        return arr
    }

    suspend fun execute(name: String, args: JSONObject): JSONObject {
        if (emergencyStopped) {
            return JSONObject().put("ok", false).put("error", "Emergency stop active on Android.")
        }
        return try {
            when (name) {
                "get_screen_ui_tree" -> requireAccessibility { it.getScreenUiTree() }
                "capture_screen" -> requireAccessibility { svc ->
                    val forceFull = args.optBoolean("force_full", false)
                    val shot = svc.captureScreenBase64(drawRulers = true, forceFull = forceFull)
                    if (shot.optBoolean("ok")) {
                        val b64 = shot.optString("jpeg_b64")
                        if (b64.isNotEmpty()) onSendVideoFrame(b64)
                        val out = JSONObject()
                            .put("ok", true)
                            .put("decision", shot.optString("decision", "full"))
                            .put("width", shot.optInt("width"))
                            .put("height", shot.optInt("height"))
                        if (shot.optString("decision") == "skip") {
                            out.put("note", shot.optString("note", "VISION_GATE: UNCHANGED"))
                        } else {
                            out.put("message", "Android screenshot with 0-1000 rulers streamed to vision.")
                        }
                        out
                    } else {
                        shot
                    }
                }
                "batch_actions" -> executeBatchActions(args)
                "tap" -> requireAccessibility { svc ->
                    val duration = if (args.optBoolean("long_press", false)) 700L else 60L
                    svc.tap(args.optDouble("x", 500.0), args.optDouble("y", 500.0), duration)
                }
                "click_text" -> requireAccessibility { svc ->
                    svc.clickByText(args.optString("text", ""))
                }
                "type_text" -> requireAccessibility { svc ->
                    svc.typeText(args.optString("text", ""), args.optBoolean("clear_first", false))
                }
                "swipe" -> requireAccessibility { svc ->
                    val dir = args.optString("direction", "").lowercase()
                    when (dir) {
                        "up" -> svc.swipe(500.0, 750.0, 500.0, 250.0)
                        "down" -> svc.swipe(500.0, 250.0, 500.0, 750.0)
                        "left" -> svc.swipe(800.0, 500.0, 200.0, 500.0)
                        "right" -> svc.swipe(200.0, 500.0, 800.0, 500.0)
                        else -> svc.swipe(
                            args.optDouble("x1", 500.0),
                            args.optDouble("y1", 700.0),
                            args.optDouble("x2", 500.0),
                            args.optDouble("y2", 300.0)
                        )
                    }
                }
                "press_global_action" -> requireAccessibility { svc ->
                    svc.runGlobalAction(args.optString("action", "HOME"))
                }
                "open_app" -> openApp(args.optString("app_name", ""))
                "open_url" -> openUrl(args.optString("url", ""))
                "set_alarm" -> setAlarm(
                    args.optInt("hour", 7),
                    args.optInt("minute", 0),
                    args.optString("label", "J.A.R.V.I.S. Alarm")
                )
                "set_timer" -> setTimer(
                    args.optInt("seconds", 60),
                    args.optString("label", "J.A.R.V.I.S. Timer")
                )
                "adjust_volume" -> adjustVolume(args.optString("direction", "up"))
                "toggle_flashlight" -> toggleFlashlight(args.optBoolean("on", true))
                "get_device_status" -> getDeviceStatus()
                "pc_remote_action" -> {
                    val action = args.optString("action", "")
                    val rawParams = args.optString("params_json", "{}")
                    val parsed = try {
                        if (rawParams.isBlank()) JSONObject() else JSONObject(rawParams)
                    } catch (_: Exception) {
                        JSONObject()
                    }
                    onPcRemoteAction(action, parsed)
                }
                "go_to_sleep" -> {
                    onSleepRequested()
                    JSONObject().put("ok", true).put("status", "going_to_sleep")
                }
                else -> JSONObject().put("ok", false).put("error", "Unknown Android tool: $name")
            }
        } catch (e: Exception) {
            JSONObject().put("ok", false).put("error", e.message ?: "Execution failed")
        }
    }

    private suspend fun executeBatchActions(args: JSONObject): JSONObject {
        val stepsArray: JSONArray = when {
            args.has("steps") && args.optJSONArray("steps") != null -> args.getJSONArray("steps")
            else -> {
                val raw = args.optString("steps_json", "").trim()
                if (raw.isEmpty()) {
                    return JSONObject().put("ok", false).put("error", "steps_json is empty")
                }
                try {
                    JSONArray(raw)
                } catch (e: Exception) {
                    return JSONObject().put("ok", false).put("error", "Invalid steps_json: ${e.message}")
                }
            }
        }

        val count = stepsArray.length().coerceAtMost(15)
        if (count == 0) {
            return JSONObject().put("ok", false).put("error", "No steps in batch_actions")
        }

        val results = JSONArray()
        for (i in 0 until count) {
            if (emergencyStopped) {
                return JSONObject()
                    .put("ok", false)
                    .put("halted_at", i)
                    .put("results", results)
                    .put("error", "Emergency stop active on Android.")
            }
            val step = stepsArray.optJSONObject(i) ?: continue
            val act = step.optString("action", "").trim().lowercase(Locale.getDefault())
            val res = when (act) {
                "wait" -> {
                    val ms = step.optLong("ms", 400L).coerceIn(50L, 5000L)
                    kotlinx.coroutines.delay(ms)
                    JSONObject().put("ok", true).put("waited_ms", ms)
                }
                "open_app", "open_url", "click_text", "tap", "type_text", "swipe",
                "press_global_action", "adjust_volume", "toggle_flashlight", "get_screen_ui_tree" -> {
                    execute(act, step)
                }
                "type" -> execute("type_text", step)
                else -> JSONObject().put("ok", false).put("error", "Unsupported batch action '$act'")
            }
            results.put(JSONObject().put("step", i).put("action", act).put("result", res))
            if (!res.optBoolean("ok", false)) {
                return JSONObject()
                    .put("ok", false)
                    .put("failed_at", i)
                    .put("results", results)
                    .put("error", res.optString("error", "Step $i failed"))
            }
        }
        return JSONObject()
            .put("ok", true)
            .put("completed", results.length())
            .put("results", results)
    }

    private suspend fun requireAccessibility(
        block: suspend (JarvisAccessibilityService) -> JSONObject
    ): JSONObject {
        val svc = JarvisAccessibilityService.instance
            ?: return JSONObject()
                .put("ok", false)
                .put("error", "J.A.R.V.I.S. Accessibility Service is not enabled. Ask user to enable it in Settings -> Accessibility.")
        return block(svc)
    }

    private suspend fun launchIntentSafely(intent: Intent) {
        intent.addFlags(
            Intent.FLAG_ACTIVITY_NEW_TASK or
                Intent.FLAG_ACTIVITY_RESET_TASK_IF_NEEDED or
                Intent.FLAG_ACTIVITY_CLEAR_TOP
        )
        // Prefer active AccessibilityService context (exempt from Android 10-15 Background Activity Launch restrictions)
        val launcherCtx: Context = JarvisAccessibilityService.instance ?: context
        withContext(Dispatchers.Main) {
            launcherCtx.startActivity(intent)
        }
    }

    private suspend fun openApp(appName: String): JSONObject {
        val raw = appName.trim()
        val query = raw.lowercase(Locale.getDefault())
        if (query.isEmpty()) return JSONObject().put("ok", false).put("error", "Empty app name")

        // 1. Handle core system intents directly (always work even if package list is restricted)
        when (query) {
            "settings", "pengaturan", "setelan" -> {
                launchIntentSafely(Intent(Settings.ACTION_SETTINGS))
                return JSONObject().put("ok", true).put("launched", "Settings")
            }
            "wifi", "wi-fi" -> {
                launchIntentSafely(Intent(Settings.ACTION_WIFI_SETTINGS))
                return JSONObject().put("ok", true).put("launched", "Wi-Fi Settings")
            }
            "bluetooth" -> {
                launchIntentSafely(Intent(Settings.ACTION_BLUETOOTH_SETTINGS))
                return JSONObject().put("ok", true).put("launched", "Bluetooth Settings")
            }
            "camera", "kamera" -> {
                launchIntentSafely(Intent(MediaStore.INTENT_ACTION_STILL_IMAGE_CAMERA))
                return JSONObject().put("ok", true).put("launched", "Camera")
            }
            "phone", "telepon", "dialer" -> {
                launchIntentSafely(Intent(Intent.ACTION_DIAL))
                return JSONObject().put("ok", true).put("launched", "Phone")
            }
        }

        val pm = context.packageManager

        // 2. Direct lookup via popular Indonesian & Xiaomi HyperOS package aliases
        val aliasPackages = KNOWN_APP_PACKAGES[query]
            ?: KNOWN_APP_PACKAGES.entries.firstOrNull { query.contains(it.key) || it.key.contains(query) }?.value

        if (aliasPackages != null) {
            for (pkg in aliasPackages) {
                val launch = pm.getLaunchIntentForPackage(pkg)
                if (launch != null) {
                    launchIntentSafely(launch)
                    return JSONObject()
                        .put("ok", true)
                        .put("launched", raw)
                        .put("package", pkg)
                }
            }
        }

        // 3. Query all launcher activities
        val mainIntent = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
        val apps = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            pm.queryIntentActivities(mainIntent, PackageManager.ResolveInfoFlags.of(0))
        } else {
            @Suppress("DEPRECATION")
            pm.queryIntentActivities(mainIntent, 0)
        }

        val exact = apps.firstOrNull {
            it.loadLabel(pm).toString().lowercase(Locale.getDefault()) == query
        }
        val partial = exact ?: apps.firstOrNull {
            val label = it.loadLabel(pm).toString().lowercase(Locale.getDefault())
            val pkg = it.activityInfo.packageName.lowercase(Locale.getDefault())
            label.contains(query) || pkg.contains(query)
        }

        if (partial != null) {
            val pkg = partial.activityInfo.packageName
            val launch = pm.getLaunchIntentForPackage(pkg)
                ?: Intent(Intent.ACTION_MAIN).apply {
                    addCategory(Intent.CATEGORY_LAUNCHER)
                    setClassName(pkg, partial.activityInfo.name)
                }
            launchIntentSafely(launch)
            return JSONObject()
                .put("ok", true)
                .put("launched", partial.loadLabel(pm).toString())
                .put("package", pkg)
        }

        // 4. Fallback: try treating query as raw package name
        pm.getLaunchIntentForPackage(raw)?.let { direct ->
            launchIntentSafely(direct)
            return JSONObject().put("ok", true).put("launched", raw).put("package", raw)
        }

        return JSONObject()
            .put("ok", false)
            .put(
                "error",
                "App '$appName' not found (visible launcher apps: ${apps.size}). " +
                    "On Xiaomi HyperOS, allow 'Get installed apps' and 'Display pop-up windows while running in background' in App info -> Other permissions."
            )
    }

    private suspend fun openUrl(url: String): JSONObject {
        var cleaned = url.trim()
        if (!cleaned.startsWith("http://") && !cleaned.startsWith("https://")) {
            cleaned = "https://$cleaned"
        }
        val intent = Intent(Intent.ACTION_VIEW, Uri.parse(cleaned))
        launchIntentSafely(intent)
        return JSONObject().put("ok", true).put("url", cleaned)
    }

    private suspend fun setAlarm(hour: Int, minute: Int, label: String): JSONObject {
        val intent = Intent(AlarmClock.ACTION_SET_ALARM).apply {
            putExtra(AlarmClock.EXTRA_HOUR, hour.coerceIn(0, 23))
            putExtra(AlarmClock.EXTRA_MINUTES, minute.coerceIn(0, 59))
            putExtra(AlarmClock.EXTRA_MESSAGE, label)
            putExtra(AlarmClock.EXTRA_SKIP_UI, true)
        }
        launchIntentSafely(intent)
        return JSONObject().put("ok", true).put("alarm", String.format(Locale.US, "%02d:%02d", hour, minute))
    }

    private suspend fun setTimer(seconds: Int, label: String): JSONObject {
        val intent = Intent(AlarmClock.ACTION_SET_TIMER).apply {
            putExtra(AlarmClock.EXTRA_LENGTH, seconds.coerceAtLeast(1))
            putExtra(AlarmClock.EXTRA_MESSAGE, label)
            putExtra(AlarmClock.EXTRA_SKIP_UI, true)
        }
        launchIntentSafely(intent)
        return JSONObject().put("ok", true).put("seconds", seconds)
    }

    private fun adjustVolume(direction: String): JSONObject {
        val am = context.getSystemService(Context.AUDIO_SERVICE) as AudioManager
        when (direction.lowercase()) {
            "up" -> am.adjustStreamVolume(AudioManager.STREAM_MUSIC, AudioManager.ADJUST_RAISE, AudioManager.FLAG_SHOW_UI)
            "down" -> am.adjustStreamVolume(AudioManager.STREAM_MUSIC, AudioManager.ADJUST_LOWER, AudioManager.FLAG_SHOW_UI)
            "mute" -> am.adjustStreamVolume(AudioManager.STREAM_MUSIC, AudioManager.ADJUST_TOGGLE_MUTE, AudioManager.FLAG_SHOW_UI)
            else -> return JSONObject().put("ok", false).put("error", "Unknown direction: $direction")
        }
        return JSONObject().put("ok", true).put("direction", direction)
    }

    private fun toggleFlashlight(on: Boolean): JSONObject {
        val cm = context.getSystemService(Context.CAMERA_SERVICE) as CameraManager
        val camId = cm.cameraIdList.firstOrNull()
            ?: return JSONObject().put("ok", false).put("error", "No camera available.")
        cm.setTorchMode(camId, on)
        return JSONObject().put("ok", true).put("flashlight", on)
    }

    private fun getDeviceStatus(): JSONObject {
        val batteryIntent = context.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
        val level = batteryIntent?.getIntExtra(BatteryManager.EXTRA_LEVEL, -1) ?: -1
        val scale = batteryIntent?.getIntExtra(BatteryManager.EXTRA_SCALE, 100) ?: 100
        val pct = if (level >= 0 && scale > 0) (level * 100) / scale else -1
        val status = batteryIntent?.getIntExtra(BatteryManager.EXTRA_STATUS, -1) ?: -1
        val charging = status == BatteryManager.BATTERY_STATUS_CHARGING || status == BatteryManager.BATTERY_STATUS_FULL
        val now = SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.getDefault()).format(Date())

        return JSONObject()
            .put("ok", true)
            .put("battery_percent", pct)
            .put("charging", charging)
            .put("local_time", now)
            .put("accessibility_enabled", JarvisAccessibilityService.instance != null)
    }

    companion object {
        private val KNOWN_APP_PACKAGES: Map<String, List<String>> = mapOf(
            "whatsapp" to listOf("com.whatsapp", "com.whatsapp.w4b"),
            "wa" to listOf("com.whatsapp", "com.whatsapp.w4b"),
            "youtube" to listOf("com.google.android.youtube"),
            "yt" to listOf("com.google.android.youtube"),
            "instagram" to listOf("com.instagram.android"),
            "ig" to listOf("com.instagram.android"),
            "tiktok" to listOf("com.zhiliaoapp.musically", "com.ss.android.ugc.trill"),
            "chrome" to listOf("com.android.chrome"),
            "browser" to listOf("com.android.chrome", "com.mi.globalbrowser", "com.android.browser"),
            "spotify" to listOf("com.spotify.music"),
            "maps" to listOf("com.google.android.apps.maps"),
            "google maps" to listOf("com.google.android.apps.maps"),
            "telegram" to listOf("org.telegram.messenger", "org.telegram.messenger.web"),
            "discord" to listOf("com.discord"),
            "gmail" to listOf("com.google.android.gm"),
            "facebook" to listOf("com.facebook.katana"),
            "fb" to listOf("com.facebook.katana"),
            "twitter" to listOf("com.twitter.android"),
            "x" to listOf("com.twitter.android"),
            "netflix" to listOf("com.netflix.mediaclient"),
            "play store" to listOf("com.android.vending"),
            "playstore" to listOf("com.android.vending"),
            "calculator" to listOf("com.miui.calculator", "com.google.android.calculator", "com.android.calculator2"),
            "kalkulator" to listOf("com.miui.calculator", "com.google.android.calculator", "com.android.calculator2"),
            "gallery" to listOf("com.miui.gallery", "com.google.android.apps.photos"),
            "galeri" to listOf("com.miui.gallery", "com.google.android.apps.photos"),
            "clock" to listOf("com.android.deskclock", "com.google.android.deskclock"),
            "jam" to listOf("com.android.deskclock", "com.google.android.deskclock"),
            "notes" to listOf("com.miui.notes", "com.google.android.keep"),
            "catatan" to listOf("com.miui.notes", "com.google.android.keep"),
            "calendar" to listOf("com.google.android.calendar", "com.xiaomi.calendar"),
            "kalender" to listOf("com.google.android.calendar", "com.xiaomi.calendar"),
            "messages" to listOf("com.google.android.apps.messaging", "com.android.mms"),
            "pesan" to listOf("com.google.android.apps.messaging", "com.android.mms"),
            "gojek" to listOf("com.gojek.app"),
            "grab" to listOf("com.grabtaxi.passenger"),
            "shopee" to listOf("com.shopee.id"),
            "tokopedia" to listOf("com.tokopedia.tkpd"),
            "dana" to listOf("id.dana"),
            "ovo" to listOf("ovo.id"),
            "bca" to listOf("com.BCA"),
            "capcut" to listOf("com.lemon.lvoverseas"),
            "canva" to listOf("com.canva.editor"),
            "mobile legends" to listOf("com.mobile.legends"),
            "ml" to listOf("com.mobile.legends"),
            "gemini" to listOf("com.google.android.apps.bard"),
            "chatgpt" to listOf("com.openai.chatgpt"),
        )
    }
}
