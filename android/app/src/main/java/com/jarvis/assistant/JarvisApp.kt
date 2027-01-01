package com.jarvis.assistant

import android.app.Application
import android.speech.tts.TextToSpeech
import com.jarvis.assistant.bridge.LanBridgeClient
import com.jarvis.assistant.control.AndroidActionExecutor
import com.jarvis.assistant.data.JarvisConfig
import com.jarvis.assistant.data.JarvisConnectionState
import com.jarvis.assistant.live.GeminiLiveClient
import com.jarvis.assistant.live.OfflineModelManager
import com.jarvis.assistant.live.SherpaVoiceEngine
import com.jarvis.assistant.ui.JarvisOverlayManager
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.launch
import java.util.Locale

class JarvisApp : Application() {

    val appScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    lateinit var config: JarvisConfig
        private set

    lateinit var offlineModelManager: OfflineModelManager
        private set

    lateinit var executor: AndroidActionExecutor
        private set

    lateinit var lanBridge: LanBridgeClient
        private set

    lateinit var liveClient: GeminiLiveClient
        private set

    lateinit var voiceEngine: SherpaVoiceEngine
        private set

    lateinit var overlayManager: JarvisOverlayManager
        private set

    private val _wakeWordEnabled = MutableStateFlow(true)
    val wakeWordEnabled: StateFlow<Boolean> = _wakeWordEnabled

    private val _backendMode = MutableStateFlow(JarvisConfig.MODE_GEMINI_LIVE)
    val backendMode: StateFlow<String> = _backendMode

    @Volatile
    private var wakingInProgress: Boolean = false

    private var tts: TextToSpeech? = null

    @Volatile
    private var ttsReady: Boolean = false

    @Volatile
    private var pendingTtsText: String? = null

    @Volatile
    var onNotificationUpdate: ((title: String, body: String) -> Unit)? = null

    override fun onCreate() {
        super.onCreate()
        config = JarvisConfig(this)
        _wakeWordEnabled.value = config.wakeWordEnabled
        _backendMode.value = config.backendMode

        val prevHandler = Thread.getDefaultUncaughtExceptionHandler()
        Thread.setDefaultUncaughtExceptionHandler { thread, throwable ->
            try {
                config.lastCrashLog = "[${thread.name}] ${throwable.javaClass.simpleName}: ${throwable.message}\n" +
                    throwable.stackTrace.take(6).joinToString("\n")
            } catch (_: Exception) {
            }
            prevHandler?.uncaughtException(thread, throwable)
        }

        offlineModelManager = OfflineModelManager(this)

        overlayManager = JarvisOverlayManager(
            appContext = this,
            onDismissClicked = {
                if (config.wakeWordEnabled || config.isMcpMode) {
                    enterStandby()
                } else {
                    com.jarvis.assistant.service.JarvisForegroundService.stopService(this)
                }
            },
        )

        lateinit var liveRef: GeminiLiveClient
        lateinit var bridgeRef: LanBridgeClient

        executor = AndroidActionExecutor(
            context = this,
            onSendVideoFrame = { b64 -> liveRef.sendVideoFrame(b64) },
            onPcRemoteAction = { action, params -> bridgeRef.callPcTool(action, params) },
            onSleepRequested = { liveRef.requestSleep(delayMs = 1500L) },
        )

        bridgeRef = LanBridgeClient(
            scope = appScope,
            localExecutor = { tool, args -> executor.execute(tool, args) },
            onAssistantReply = { reply -> handleMcpReplyFromWindows(reply) },
        )
        lanBridge = bridgeRef

        liveRef = GeminiLiveClient(
            scope = appScope,
            config = config,
            executor = executor,
            onSlept = {
                wakingInProgress = false
                overlayManager.hide()
                if (config.wakeWordEnabled && !config.isMcpMode) {
                    appScope.launch {
                        delay(250L)
                        enterStandby()
                    }
                }
            },
        )
        liveClient = liveRef

        voiceEngine = SherpaVoiceEngine(
            context = this,
            modelManager = offlineModelManager,
            onWakeStarted = { partialHint ->
                wakingInProgress = true
                val sub = if (partialHint.isNotEmpty()) "YOU: $partialHint" else "Mendengarkan..."
                overlayManager.show(JarvisConnectionState.ONLINE, "J.A.R.V.I.S. • AKTIF", sub)
                onNotificationUpdate?.invoke("J.A.R.V.I.S. Aktif", sub)
                if (!config.isMcpMode) {
                    // Pre-connect Gemini Live WebSocket in parallel while capturing post-wake voice!
                    liveClient.preConnect()
                }
            },
            onWakePartialUpdate = { partialText ->
                if (wakingInProgress) {
                    val sub = if (partialText.isNotEmpty()) "YOU: $partialText" else "Mendengarkan..."
                    overlayManager.update(JarvisConnectionState.ONLINE, "J.A.R.V.I.S. • MENDENGARKAN", sub)
                }
            },
            onWakeAudioReady = { pcm16k ->
                val sub = if (pcm16k.isNotEmpty()) "Memproses suara Anda..." else "Menjawab..."
                overlayManager.show(JarvisConnectionState.CONNECTING, "J.A.R.V.I.S. • MEMPROSES", sub)
                appScope.launch {
                    delay(60L)
                    wakingInProgress = false
                    liveClient.activateWithBufferedAudio(pcm16k = pcm16k, autoGreetIfEmpty = true)
                }
            },
            onMcpTextCommand = { commandText ->
                wakingInProgress = false
                dispatchMcpCommand(commandText)
            },
            onLevel = { lv ->
                liveClient.setExternalMicLevel(lv)
                if (wakingInProgress) {
                    overlayManager.updateAudioLevels(lv, 0f)
                }
            },
            onStatus = { detail ->
                if (!wakingInProgress) {
                    liveClient.setStandbyUi(detail)
                }
            },
        )

        startOverlaySyncObservers()

        if (config.pcBridgeHost.isNotBlank() && config.pcBridgePin.isNotBlank()) {
            appScope.launch {
                lanBridge.connect(config.pcBridgeHost, config.pcBridgePort, config.pcBridgePin)
            }
        }
    }

    @Synchronized
    private fun ensureTtsInitialized() {
        if (tts != null) return
        try {
            tts = TextToSpeech(this) { status ->
                if (status == TextToSpeech.SUCCESS) {
                    val idLocale = Locale("id", "ID")
                    val res = tts?.setLanguage(idLocale)
                    if (res == TextToSpeech.LANG_MISSING_DATA || res == TextToSpeech.LANG_NOT_SUPPORTED) {
                        tts?.setLanguage(Locale.getDefault())
                    }
                    tts?.setSpeechRate(1.06f)
                    ttsReady = true
                    pendingTtsText?.let { queued ->
                        pendingTtsText = null
                        speakOutLoud(queued)
                    }
                }
            }
        } catch (_: Exception) {
            ttsReady = false
        }
    }

    fun speakOutLoud(text: String) {
        val cleaned = text.trim()
        if (cleaned.isEmpty()) return
        if (!ttsReady) {
            pendingTtsText = cleaned
            ensureTtsInitialized()
            return
        }
        try {
            tts?.speak(cleaned, TextToSpeech.QUEUE_FLUSH, null, "jarvis_mcp_${System.currentTimeMillis()}")
        } catch (_: Exception) {
        }
    }

    private fun dispatchMcpCommand(text: String) {
        val cleaned = text.trim()
        if (cleaned.isEmpty()) return
        liveClient.appendExternalTranscript("YOU", cleaned)
        val ok = lanBridge.sendVoiceCommand(cleaned)
        if (ok) {
            liveClient.setExternalState(
                JarvisConnectionState.ACTING,
                "Antigravity MCP memproses...",
                "YOU: $cleaned"
            )
        } else {
            liveClient.setExternalState(
                JarvisConnectionState.ERROR,
                "PC LAN Bridge belum tersambung (cek Settings -> IP & PIN Windows)",
                "PC Bridge belum konek"
            )
        }
    }

    private fun handleMcpReplyFromWindows(reply: String) {
        liveClient.appendExternalTranscript("J.A.R.V.I.S.", reply)
        liveClient.setExternalState(
            JarvisConnectionState.SPEAKING,
            "Antigravity MCP menjawab",
            reply
        )
        speakOutLoud(reply)
        appScope.launch {
            // Keep Siri overlay visible while TTS speaks, then return quietly to Standby
            val holdMs = (reply.length * 55L).coerceIn(2400L, 8500L)
            delay(holdMs)
            if (liveClient.state.value == JarvisConnectionState.SPEAKING && config.isMcpMode) {
                if (voiceEngine.isRunning) {
                    liveClient.setStandbyUi(
                        if (config.wakeWordEnabled) {
                            "Offline Standby (MCP • 0 API Key) • Bilang \"Jarvis\""
                        } else {
                            "Hands-Free MCP (0 API Key) • Langsung bicara"
                        }
                    )
                } else {
                    liveClient.setExternalState(JarvisConnectionState.OFFLINE, "MCP siap")
                }
            }
        }
    }

    fun sendUserText(text: String) {
        val cleaned = text.trim()
        if (cleaned.isEmpty()) return
        if (config.isMcpMode) {
            dispatchMcpCommand(cleaned)
        } else {
            if (liveClient.state.value == JarvisConnectionState.OFFLINE ||
                liveClient.state.value == JarvisConnectionState.STANDBY ||
                liveClient.state.value == JarvisConnectionState.ERROR
            ) {
                wakeUpNow(initialPrompt = cleaned, autoGreetIfEmpty = false)
            } else {
                liveClient.sendTextCommand(cleaned)
            }
        }
    }

    private fun startOverlaySyncObservers() {
        appScope.launch {
            combine(
                liveClient.state,
                liveClient.statusDetail,
                liveClient.latestSubtitle,
            ) { state, detail, subtitle ->
                Triple(state, detail, subtitle)
            }.collect { (state, detail, subtitle) ->
                if (wakingInProgress) return@collect
                when (state) {
                    JarvisConnectionState.CONNECTING -> {
                        overlayManager.show(state, "J.A.R.V.I.S. • MENGHUBUNGKAN", subtitle.ifBlank { detail })
                    }
                    JarvisConnectionState.ONLINE -> {
                        overlayManager.show(state, "J.A.R.V.I.S. • MENDENGARKAN", subtitle.ifBlank { detail })
                    }
                    JarvisConnectionState.SPEAKING -> {
                        overlayManager.show(state, "J.A.R.V.I.S. • MENJAWAB", subtitle.ifBlank { detail })
                    }
                    JarvisConnectionState.ACTING -> {
                        overlayManager.show(state, "J.A.R.V.I.S. • MENJALANKAN", detail)
                    }
                    JarvisConnectionState.STANDBY, JarvisConnectionState.OFFLINE -> {
                        overlayManager.hide()
                    }
                    JarvisConnectionState.ERROR -> {
                        overlayManager.show(state, "J.A.R.V.I.S. • ERROR", detail)
                        delay(2800L)
                        if (liveClient.state.value == JarvisConnectionState.ERROR) {
                            overlayManager.hide()
                        }
                    }
                }
            }
        }

        appScope.launch {
            combine(liveClient.micLevel, liveClient.speakerLevel) { mic, spk ->
                Pair(mic, spk)
            }.collect { (mic, spk) ->
                overlayManager.updateAudioLevels(mic, spk)
            }
        }
    }

    fun setBackendMode(mode: String) {
        val prev = config.backendMode
        config.backendMode = mode
        _backendMode.value = config.backendMode
        if (prev != config.backendMode && (voiceEngine.isRunning || liveClient.state.value != JarvisConnectionState.OFFLINE)) {
            stopAll(emergency = false)
        }
    }

    fun setWakeWordEnabled(enabled: Boolean) {
        config.wakeWordEnabled = enabled
        _wakeWordEnabled.value = enabled
        voiceEngine.requireWakeWord = enabled
        if (!enabled && voiceEngine.isRunning && !config.isMcpMode) {
            wakingInProgress = false
            voiceEngine.stop()
            liveClient.stop()
            overlayManager.hide()
        }
    }

    fun enterStandby() {
        wakingInProgress = false
        overlayManager.hide()
        liveClient.stop()
        val detail = if (config.isMcpMode) {
            if (config.wakeWordEnabled) {
                "Offline Standby (MCP • 0 API Key) • Bilang \"Jarvis\""
            } else {
                "Hands-Free MCP (0 API Key) • Langsung bicara"
            }
        } else {
            "Offline Standby (Silero+Sherpa) • Bilang \"Jarvis\""
        }
        liveClient.setStandbyUi(detail)
        onNotificationUpdate?.invoke(
            if (config.isMcpMode) "J.A.R.V.I.S. Antigravity MCP (0 API Key)" else "J.A.R.V.I.S. Offline Standby (0 Kuota)",
            "Bilang \"Jarvis\" — tanpa beep, langsung jawab"
        )
        voiceEngine.start(isMcpMode = config.isMcpMode, requireWake = config.wakeWordEnabled)
    }

    fun wakeUpNow(initialPrompt: String = "", autoGreetIfEmpty: Boolean = true) {
        if (config.isMcpMode) {
            if (initialPrompt.isNotBlank()) {
                dispatchMcpCommand(initialPrompt)
            } else {
                enterStandby()
            }
            return
        }
        wakingInProgress = false
        voiceEngine.stop()
        overlayManager.show(
            JarvisConnectionState.CONNECTING,
            "J.A.R.V.I.S. • AKTIF",
            if (initialPrompt.isNotBlank()) "YOU: $initialPrompt" else "Menghubungkan..."
        )
        onNotificationUpdate?.invoke(
            "J.A.R.V.I.S. Aktif",
            "Mendengarkan • Otomatis tidur setelah 10 dtk diam"
        )
        liveClient.activateSession(initialPrompt = initialPrompt, autoGreetIfEmpty = autoGreetIfEmpty)
    }

    fun stopAll(emergency: Boolean = false) {
        wakingInProgress = false
        voiceEngine.stop()
        try {
            tts?.stop()
        } catch (_: Exception) {
        }
        overlayManager.hide()
        if (emergency) {
            liveClient.emergencyStop()
        } else {
            liveClient.stop()
        }
    }
}
