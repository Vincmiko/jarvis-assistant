package com.jarvis.assistant.live

import android.util.Base64
import com.jarvis.assistant.control.AndroidActionExecutor
import com.jarvis.assistant.data.JarvisConfig
import com.jarvis.assistant.data.JarvisConnectionState
import com.jarvis.assistant.data.ToolLogEntry
import com.jarvis.assistant.data.TranscriptEntry
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okio.ByteString
import org.json.JSONArray
import org.json.JSONObject
import java.util.UUID
import java.util.concurrent.TimeUnit

/**
 * Direct OkHttp WebSocket client for Gemini Live (`gemini-live-1`, `v1beta` BidiGenerateContent).
 *
 * Siri-style improvements:
 * - Supports [preConnect] so TCP/TLS + Gemini setup finishes while the user is still speaking
 *   their wake-word command (zero mic conflict with SpeechRecognizer).
 * - [activateSession] starts AudioEngine and immediately dispatches either the user's captured
 *   command OR an instant wake greeting ("Ya, ada apa?") so 1 call is always enough.
 * - Smart auto-sleep after ~10s of silence once Jarvis finishes speaking (when Wake Word is ON),
 *   returning cleanly to 0-quota Standby just like Siri.
 */
class GeminiLiveClient(
    private val scope: CoroutineScope,
    private val config: JarvisConfig,
    private val executor: AndroidActionExecutor,
    private val onSlept: () -> Unit = {},
) {
    private val httpClient = OkHttpClient.Builder()
        .readTimeout(0, TimeUnit.MILLISECONDS)
        .pingInterval(25, TimeUnit.SECONDS)
        .build()

    private val _state = MutableStateFlow(JarvisConnectionState.OFFLINE)
    val state: StateFlow<JarvisConnectionState> = _state

    private val _statusDetail = MutableStateFlow("Tap Arc Reactor untuk mulai")
    val statusDetail: StateFlow<String> = _statusDetail

    private val _latestSubtitle = MutableStateFlow("Mendengarkan...")
    val latestSubtitle: StateFlow<String> = _latestSubtitle

    private val _micLevel = MutableStateFlow(0f)
    val micLevel: StateFlow<Float> = _micLevel

    private val _speakerLevel = MutableStateFlow(0f)
    val speakerLevel: StateFlow<Float> = _speakerLevel

    private val _isMuted = MutableStateFlow(false)
    val isMuted: StateFlow<Boolean> = _isMuted

    private val _transcripts = MutableStateFlow<List<TranscriptEntry>>(emptyList())
    val transcripts: StateFlow<List<TranscriptEntry>> = _transcripts

    private val _toolLogs = MutableStateFlow<List<ToolLogEntry>>(emptyList())
    val toolLogs: StateFlow<List<ToolLogEntry>> = _toolLogs

    private var webSocket: WebSocket? = null

    @Volatile
    private var setupComplete = false

    @Volatile
    private var audioActivated = false

    @Volatile
    private var manualDisconnect = false

    @Volatile
    private var sleepScheduled = false

    @Volatile
    private var lastUserActivityMs = 0L

    private var pendingInitialPrompt: String = ""
    private var pendingInitialAudio: ByteArray? = null
    private var pendingAutoGreet: Boolean = false
    private var resumptionHandle: String? = null
    private var reconnectJob: Job? = null
    private var sleepJob: Job? = null
    private var autoSleepJob: Job? = null

    private var currentUserTurnId: String? = null
    private var currentUserTurnText: String = ""
    private var currentModelTurnId: String? = null
    private var currentModelTurnText: String = ""

    private val audioEngine = AudioEngine(
        scope = scope,
        onMicChunk = { pcm -> sendAudioChunk(pcm) },
        onMicLevel = { lv ->
            _micLevel.value = lv
            if (lv > 0.16f && _state.value == JarvisConnectionState.ONLINE) {
                lastUserActivityMs = System.currentTimeMillis()
            }
        },
        onSpeakerLevel = { lv -> _speakerLevel.value = lv },
    )

    fun setStandbyUi(detail: String) {
        _state.value = JarvisConnectionState.STANDBY
        _statusDetail.value = detail
        _latestSubtitle.value = detail
    }

    fun setExternalState(state: JarvisConnectionState, detail: String, subtitle: String = detail) {
        _state.value = state
        _statusDetail.value = detail
        _latestSubtitle.value = subtitle
    }

    fun appendExternalTranscript(speaker: String, text: String) {
        val cleaned = text.trim()
        if (cleaned.isEmpty()) return
        appendOrUpdateTranscript(UUID.randomUUID().toString(), speaker, cleaned, replace = true)
    }

    fun setExternalMicLevel(level: Float) {
        if (_state.value == JarvisConnectionState.STANDBY || !audioActivated) {
            _micLevel.value = level
        }
    }

    fun setOverlaySubtitle(text: String) {
        _latestSubtitle.value = text
    }

    /**
     * Pre-connects WebSocket + Gemini setup WITHOUT opening AudioRecord yet.
     * Called the instant "Jarvis" is heard so the connection is ready by the time
     * the user finishes speaking their command.
     */
    fun preConnect() {
        val key = config.apiKey
        if (key.isBlank()) {
            _state.value = JarvisConnectionState.ERROR
            _statusDetail.value = "Masukkan Gemini API Key di Settings dulu"
            return
        }
        if (webSocket != null && !manualDisconnect) return

        sleepJob?.cancel()
        autoSleepJob?.cancel()
        sleepScheduled = false
        manualDisconnect = false
        audioActivated = false
        pendingInitialPrompt = ""
        pendingInitialAudio = null
        pendingAutoGreet = false
        executor.emergencyStopped = false
        connectSocket(isResume = false, keepQuietUi = true)
    }

    /**
     * Activates Gemini Live with raw 16 kHz PCM captured right after offline Sherpa KWS "Jarvis".
     * If [pcm16k] is non-empty, flushes your actual spoken voice straight into Gemini Live!
     */
    fun activateWithBufferedAudio(pcm16k: ByteArray, autoGreetIfEmpty: Boolean = true) {
        if (pcm16k.isEmpty()) {
            activateSession(initialPrompt = "", autoGreetIfEmpty = autoGreetIfEmpty)
            return
        }
        val key = config.apiKey
        if (key.isBlank()) {
            _state.value = JarvisConnectionState.ERROR
            _statusDetail.value = "Masukkan Gemini API Key di Settings dulu"
            return
        }
        sleepJob?.cancel()
        autoSleepJob?.cancel()
        sleepScheduled = false
        manualDisconnect = false
        executor.emergencyStopped = false
        audioActivated = true
        lastUserActivityMs = System.currentTimeMillis()

        pendingInitialPrompt = ""
        pendingInitialAudio = pcm16k
        pendingAutoGreet = false
        _latestSubtitle.value = "Memproses suara Anda..."

        if (webSocket != null && setupComplete) {
            onReadyAndActivated()
        } else if (webSocket == null) {
            connectSocket(isResume = false, keepQuietUi = false)
        } else {
            _state.value = JarvisConnectionState.CONNECTING
            _statusDetail.value = "Mengirim suara..."
        }
    }

    /**
     * Starts AudioEngine and dispatches [initialPrompt] (or instant greeting if empty).
     * Reuses an already pre-connected WebSocket if available!
     */
    fun activateSession(initialPrompt: String = "", autoGreetIfEmpty: Boolean = true) {
        val key = config.apiKey
        if (key.isBlank()) {
            _state.value = JarvisConnectionState.ERROR
            _statusDetail.value = "Masukkan Gemini API Key di Settings dulu"
            return
        }
        sleepJob?.cancel()
        autoSleepJob?.cancel()
        sleepScheduled = false
        manualDisconnect = false
        executor.emergencyStopped = false
        audioActivated = true
        lastUserActivityMs = System.currentTimeMillis()

        val cleaned = initialPrompt.trim()
        pendingInitialPrompt = cleaned
        pendingInitialAudio = null
        pendingAutoGreet = cleaned.isEmpty() && autoGreetIfEmpty

        if (cleaned.isNotEmpty()) {
            _latestSubtitle.value = "YOU: $cleaned"
        }

        if (webSocket != null && setupComplete) {
            onReadyAndActivated()
        } else if (webSocket == null) {
            connectSocket(isResume = false, keepQuietUi = false)
        } else {
            _state.value = JarvisConnectionState.CONNECTING
            _statusDetail.value = "Menjawab..."
        }
    }

    fun start(initialPrompt: String = "") {
        activateSession(initialPrompt = initialPrompt, autoGreetIfEmpty = false)
    }

    fun requestSleep(delayMs: Long = 1600L, playTone: Boolean = true) {
        if (sleepScheduled || manualDisconnect) return
        sleepScheduled = true
        autoSleepJob?.cancel()
        sleepJob?.cancel()
        sleepJob = scope.launch(Dispatchers.IO) {
            if (delayMs > 0L) {
                delay(delayMs)
            }
            // Wait briefly if Jarvis is still mid-word on goodbye (capped at 2.5s)
            var waited = 0L
            while (audioEngine.isActivelyPlaying() && waited < 2500L) {
                delay(150L)
                waited += 150L
            }
            if (playTone) {
                WakeWordListener.playChime(rising = false)
            }
            stop()
            logTool("go_to_sleep", "Standby (0 kuota API)", true)
            onSlept()
        }
    }

    fun stop() {
        manualDisconnect = true
        sleepScheduled = false
        audioActivated = false
        sleepJob?.cancel()
        sleepJob = null
        autoSleepJob?.cancel()
        autoSleepJob = null
        reconnectJob?.cancel()
        reconnectJob = null
        setupComplete = false
        resumptionHandle = null
        pendingInitialPrompt = ""
        pendingInitialAudio = null
        pendingAutoGreet = false
        audioEngine.stop()
        webSocket?.close(1000, "User stopped")
        webSocket = null
        _state.value = JarvisConnectionState.OFFLINE
        _statusDetail.value = "Disconnected"
    }

    fun emergencyStop() {
        executor.emergencyStopped = true
        audioEngine.flushPlayback()
        stop()
        _state.value = JarvisConnectionState.ERROR
        _statusDetail.value = "EMERGENCY STOP — Semua aksi dihentikan"
    }

    fun setMuted(muted: Boolean) {
        audioEngine.isMuted = muted
        _isMuted.value = muted
    }

    fun sendVideoFrame(jpegBase64: String) {
        if (!setupComplete) return
        val payload = JSONObject().put(
            "realtimeInput",
            JSONObject().put(
                "video",
                JSONObject()
                    .put("mimeType", "image/jpeg")
                    .put("data", jpegBase64)
            )
        )
        webSocket?.send(payload.toString())
    }

    fun sendTextCommand(text: String, displayInUi: Boolean = true) {
        val cleaned = text.trim()
        if (cleaned.isEmpty() || !setupComplete) return
        autoSleepJob?.cancel()
        lastUserActivityMs = System.currentTimeMillis()
        audioEngine.flushPlayback()
        val payload = JSONObject().put(
            "realtimeInput",
            JSONObject().put("text", cleaned)
        )
        webSocket?.send(payload.toString())
        if (displayInUi) {
            _latestSubtitle.value = "YOU: $cleaned"
            appendOrUpdateTranscript(UUID.randomUUID().toString(), "YOU", cleaned, replace = true)
        }
    }

    private fun onReadyAndActivated() {
        val initial = pendingInitialPrompt
        val initialAudio = pendingInitialAudio
        val greet = pendingAutoGreet
        pendingInitialPrompt = ""
        pendingInitialAudio = null
        pendingAutoGreet = false

        _state.value = JarvisConnectionState.ONLINE
        _statusDetail.value = "Mendengarkan..."

        when {
            initialAudio != null && initialAudio.isNotEmpty() -> {
                _statusDetail.value = "Memproses suara..."
                scope.launch(Dispatchers.IO) {
                    // Flush captured post-wake PCM in 100ms chunks so Gemini hears the exact spoken command
                    val chunkBytes = 3200
                    var offset = 0
                    while (offset < initialAudio.size && setupComplete && !manualDisconnect) {
                        val end = (offset + chunkBytes).coerceAtMost(initialAudio.size)
                        sendAudioChunk(initialAudio.copyOfRange(offset, end))
                        offset = end
                    }
                    // Trailing 500ms silence triggers Gemini Live server VAD immediately
                    val silenceChunk = ByteArray(chunkBytes)
                    repeat(5) {
                        if (setupComplete && !manualDisconnect) {
                            sendAudioChunk(silenceChunk)
                        }
                    }
                    if (!manualDisconnect) {
                        audioEngine.start()
                    }
                }
            }
            initial.isNotEmpty() -> {
                audioEngine.start()
                _statusDetail.value = "Memproses perintah..."
                sendTextCommand(initial, displayInUi = true)
            }
            greet -> {
                audioEngine.start()
                _statusDetail.value = "Menjawab..."
                sendTextCommand(
                    "[Wake word detected] User baru saja memanggil 'Jarvis'. Langsung jawab singkat 2-4 kata seperti 'Ya, ada apa?' atau 'Iya bos?' lalu tunggu perintahnya.",
                    displayInUi = false
                )
            }
            else -> {
                audioEngine.start()
                scheduleAutoSleepIfNeeded()
            }
        }
    }

    private fun scheduleAutoSleepIfNeeded() {
        if (!config.wakeWordEnabled || manualDisconnect || sleepScheduled) return
        autoSleepJob?.cancel()
        autoSleepJob = scope.launch(Dispatchers.IO) {
            // Wait for any buffered speaker audio to finish playing first
            while (isActive && audioEngine.isActivelyPlaying()) {
                delay(200L)
            }
            if (!isActive || manualDisconnect || sleepScheduled) return@launch

            lastUserActivityMs = System.currentTimeMillis()
            val idleLimitMs = 10_000L

            while (isActive && !manualDisconnect && !sleepScheduled) {
                delay(400L)
                if (_state.value == JarvisConnectionState.SPEAKING ||
                    _state.value == JarvisConnectionState.ACTING ||
                    audioEngine.isActivelyPlaying()
                ) {
                    return@launch
                }
                val idleMs = System.currentTimeMillis() - lastUserActivityMs
                if (idleMs >= idleLimitMs) {
                    requestSleep(delayMs = 0L, playTone = false)
                    return@launch
                }
            }
        }
    }

    private fun sendAudioChunk(pcm16k: ByteArray) {
        if (!setupComplete || !audioActivated) return
        val b64 = Base64.encodeToString(pcm16k, Base64.NO_WRAP)
        val payload = JSONObject().put(
            "realtimeInput",
            JSONObject().put(
                "audio",
                JSONObject()
                    .put("mimeType", "audio/pcm;rate=16000")
                    .put("data", b64)
            )
        )
        webSocket?.send(payload.toString())
    }

    private fun connectSocket(isResume: Boolean, keepQuietUi: Boolean) {
        setupComplete = false
        if (!keepQuietUi) {
            _state.value = JarvisConnectionState.CONNECTING
            _statusDetail.value = if (isResume) "Menyambung ulang..." else "Menghubungkan J.A.R.V.I.S..."
        }

        val wsUrl =
            "wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent?key=${config.apiKey}"
        val request = Request.Builder().url(wsUrl).build()

        webSocket = httpClient.newWebSocket(request, object : WebSocketListener() {
            override fun onOpen(ws: WebSocket, response: Response) {
                ws.send(buildSetupJson().toString())
            }

            override fun onMessage(ws: WebSocket, text: String) {
                handleServerJson(text)
            }

            override fun onMessage(ws: WebSocket, bytes: ByteString) {
                handleServerJson(bytes.utf8())
            }

            override fun onFailure(ws: WebSocket, t: Throwable, response: Response?) {
                setupComplete = false
                webSocket = null
                if (manualDisconnect) return
                val msg = t.message ?: "Network error"
                if (resumptionHandle != null && audioActivated) {
                    scheduleReconnect()
                } else {
                    audioEngine.stop()
                    _state.value = JarvisConnectionState.ERROR
                    _statusDetail.value = "Error: $msg"
                    _latestSubtitle.value = "Koneksi gagal: $msg"
                }
            }

            override fun onClosed(ws: WebSocket, code: Int, reason: String) {
                setupComplete = false
                webSocket = null
                if (manualDisconnect) return
                if ((code == 1008 || resumptionHandle != null) && audioActivated) {
                    scheduleReconnect()
                } else {
                    audioEngine.stop()
                    _state.value = JarvisConnectionState.OFFLINE
                    _statusDetail.value = "Closed ($code): ${reason.ifBlank { "session ended" }}"
                }
            }
        })
    }

    private fun scheduleReconnect() {
        reconnectJob?.cancel()
        reconnectJob = scope.launch(Dispatchers.IO) {
            delay(650)
            if (!manualDisconnect) {
                connectSocket(isResume = true, keepQuietUi = false)
            }
        }
    }

    private fun buildSetupJson(): JSONObject {
        val modelName = config.model.let { if (it.startsWith("models/")) it else "models/$it" }

        val speechConfig = JSONObject().put(
            "voiceConfig",
            JSONObject().put(
                "prebuiltVoiceConfig",
                JSONObject().put("voiceName", config.voice)
            )
        )

        val generationConfig = JSONObject()
            .put("responseModalities", JSONArray().put("AUDIO"))
            .put("speechConfig", speechConfig)

        val tools = JSONArray()
            .put(JSONObject().put("googleSearch", JSONObject()))
            .put(JSONObject().put("functionDeclarations", executor.buildFunctionDeclarations()))

        val sessionResumption = JSONObject()
        resumptionHandle?.let { sessionResumption.put("handle", it) }

        val vadConfig = JSONObject().put(
            "automaticActivityDetection",
            JSONObject().put("silenceDurationMs", 550)
        )

        val setup = JSONObject()
            .put("model", modelName)
            .put("generationConfig", generationConfig)
            .put(
                "systemInstruction",
                JSONObject().put(
                    "parts",
                    JSONArray().put(JSONObject().put("text", config.systemInstruction))
                )
            )
            .put("tools", tools)
            .put("realtimeInputConfig", vadConfig)
            .put("inputAudioTranscription", JSONObject())
            .put("outputAudioTranscription", JSONObject())
            .put("sessionResumption", sessionResumption)
            .put(
                "contextWindowCompression",
                JSONObject().put("slidingWindow", JSONObject())
            )

        return JSONObject().put("setup", setup)
    }

    private fun handleServerJson(raw: String) {
        val msg = try {
            JSONObject(raw)
        } catch (_: Exception) {
            return
        }

        if (msg.has("setupComplete")) {
            setupComplete = true
            if (audioActivated) {
                onReadyAndActivated()
            }
            return
        }

        msg.optJSONObject("sessionResumptionUpdate")?.let { update ->
            val newHandle = update.optString("newHandle", "")
            if (newHandle.isNotEmpty() && update.optBoolean("resumable", true)) {
                resumptionHandle = newHandle
            }
        }

        if (msg.has("goAway")) {
            scheduleReconnect()
        }

        msg.optJSONObject("serverContent")?.let { sc ->
            if (sc.optBoolean("interrupted", false)) {
                autoSleepJob?.cancel()
                lastUserActivityMs = System.currentTimeMillis()
                audioEngine.flushPlayback()
                currentModelTurnId = null
                currentModelTurnText = ""
                _state.value = JarvisConnectionState.ONLINE
                _statusDetail.value = "Mendengarkan..."
            }

            sc.optJSONObject("modelTurn")?.optJSONArray("parts")?.let { parts ->
                for (i in 0 until parts.length()) {
                    val part = parts.optJSONObject(i) ?: continue
                    val inlineData = part.optJSONObject("inlineData") ?: continue
                    val b64 = inlineData.optString("data", "")
                    if (b64.isNotEmpty()) {
                        autoSleepJob?.cancel()
                        _state.value = JarvisConnectionState.SPEAKING
                        _statusDetail.value = "J.A.R.V.I.S. menjawab..."
                        val pcm = Base64.decode(b64, Base64.DEFAULT)
                        audioEngine.enqueuePlayback(pcm)
                    }
                }
            }

            sc.optJSONObject("inputTranscription")?.optString("text")?.takeIf { it.isNotBlank() }?.let { txt ->
                autoSleepJob?.cancel()
                lastUserActivityMs = System.currentTimeMillis()
                val id = currentUserTurnId ?: UUID.randomUUID().toString().also {
                    currentUserTurnId = it
                    currentUserTurnText = ""
                }
                currentUserTurnText += txt
                _latestSubtitle.value = "YOU: ${currentUserTurnText.trim()}"
                appendOrUpdateTranscript(id, "YOU", txt, replace = false)
                if (WakeWordListener.matchesSleepWord(currentUserTurnText)) {
                    requestSleep(delayMs = 1800L)
                }
            }

            sc.optJSONObject("outputTranscription")?.optString("text")?.takeIf { it.isNotBlank() }?.let { txt ->
                autoSleepJob?.cancel()
                val id = currentModelTurnId ?: UUID.randomUUID().toString().also {
                    currentModelTurnId = it
                    currentModelTurnText = ""
                }
                currentModelTurnText += txt
                _latestSubtitle.value = currentModelTurnText.trim()
                appendOrUpdateTranscript(id, "J.A.R.V.I.S.", txt, replace = false)
            }

            if (sc.optBoolean("turnComplete", false)) {
                currentUserTurnId = null
                currentUserTurnText = ""
                currentModelTurnId = null
                currentModelTurnText = ""
                if (_state.value != JarvisConnectionState.ACTING) {
                    _state.value = JarvisConnectionState.ONLINE
                    _statusDetail.value = "Mendengarkan lanjutan..."
                    scheduleAutoSleepIfNeeded()
                }
            }
        }

        msg.optJSONObject("toolCall")?.optJSONArray("functionCalls")?.let { calls ->
            autoSleepJob?.cancel()
            scope.launch(Dispatchers.IO) {
                _state.value = JarvisConnectionState.ACTING
                val responses = JSONArray()
                for (i in 0 until calls.length()) {
                    val call = calls.optJSONObject(i) ?: continue
                    val id = call.optString("id")
                    val name = call.optString("name")
                    val args = call.optJSONObject("args") ?: JSONObject()
                    val friendly = friendlyActionLabel(name, args)
                    _statusDetail.value = friendly
                    _latestSubtitle.value = friendly

                    val res = executor.execute(name, args)
                    val ok = res.optBoolean("ok", true)
                    logTool(name, "$args -> ${res.toString().take(160)}", ok)

                    responses.put(
                        JSONObject()
                            .put("id", id)
                            .put("name", name)
                            .put("response", res)
                    )
                }
                val reply = JSONObject().put(
                    "toolResponse",
                    JSONObject().put("functionResponses", responses)
                )
                webSocket?.send(reply.toString())
                if (_state.value == JarvisConnectionState.ACTING) {
                    _state.value = JarvisConnectionState.ONLINE
                    _statusDetail.value = "Mendengarkan..."
                }
            }
        }
    }

    private fun friendlyActionLabel(name: String, args: JSONObject): String {
        return when (name) {
            "open_app" -> "Membuka ${args.optString("app_name", "aplikasi")}..."
            "open_url" -> "Membuka tautan..."
            "click_text" -> "Menekan '${args.optString("text", "")}'..."
            "tap" -> "Menyentuh layar..."
            "type_text" -> "Mengetik teks..."
            "swipe" -> "Menggeser layar..."
            "get_screen_ui_tree", "capture_screen" -> "Melihat layar..."
            "toggle_flashlight" -> if (args.optBoolean("on", true)) "Menyalakan senter..." else "Mematikan senter..."
            "set_alarm" -> "Memasang alarm..."
            "set_timer" -> "Memasang timer..."
            "batch_actions" -> "Menjalankan rangkaian aksi..."
            "pc_remote_action" -> "Mengontrol laptop Windows..."
            "go_to_sleep" -> "Kembali ke Standby..."
            else -> "Menjalankan $name..."
        }
    }

    private fun appendOrUpdateTranscript(id: String, speaker: String, chunk: String, replace: Boolean) {
        val current = _transcripts.value.toMutableList()
        val idx = current.indexOfFirst { it.id == id }
        if (idx >= 0) {
            val prev = current[idx]
            val merged = if (replace) chunk else (prev.text + chunk)
            current[idx] = prev.copy(text = merged)
        } else {
            current.add(TranscriptEntry(id = id, speaker = speaker, text = chunk))
        }
        _transcripts.value = current.takeLast(50)
    }

    private fun logTool(name: String, summary: String, ok: Boolean) {
        val list = _toolLogs.value.toMutableList()
        list.add(ToolLogEntry(id = UUID.randomUUID().toString(), toolName = name, summary = summary, ok = ok))
        _toolLogs.value = list.takeLast(40)
    }
}
