package com.jarvis.assistant.live

import android.annotation.SuppressLint
import android.content.Context
import android.content.Intent
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import com.k2fsa.sherpa.onnx.FeatureConfig
import com.k2fsa.sherpa.onnx.KeywordSpotter
import com.k2fsa.sherpa.onnx.KeywordSpotterConfig
import com.k2fsa.sherpa.onnx.OnlineModelConfig
import com.k2fsa.sherpa.onnx.OnlineRecognizer
import com.k2fsa.sherpa.onnx.OnlineRecognizerConfig
import com.k2fsa.sherpa.onnx.OnlineStream
import com.k2fsa.sherpa.onnx.OnlineTransducerModelConfig
import com.k2fsa.sherpa.onnx.SileroVadModelConfig
import com.k2fsa.sherpa.onnx.Vad
import com.k2fsa.sherpa.onnx.VadModelConfig
import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.ArrayDeque
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.math.sqrt

/**
 * 100% Offline Zero-Beep Silero VAD + Sherpa-ONNX Wake Word & Streaming STT Engine for Android.
 *
 * Replaces Android SpeechRecognizer's noisy beep loop in Standby with native ONNX Runtime on
 * raw 16 kHz AudioRecord (512-sample / 32 ms frames, 250 ms pre-roll ring buffer, 0 API quota):
 *
 * - Gemini Live Mode (`mcpMode = false`):
 *   Detects "Jarvis" offline -> immediately fires [onWakeStarted] (Siri overlay + WebSocket
 *   pre-connect) -> keeps recording any trailing command on the SAME AudioRecord gated by Silero
 *   VAD -> hands raw 16 kHz PCM to [onWakeAudioReady] so Gemini Live hears your real voice in
 *   one seamless breath!
 *
 * - Antigravity MCP Mode (`mcpMode = true`, 0 API Key):
 *   Detects "Jarvis" offline (or listens directly when wake word is OFF) -> transcribes command
 *   locally using the optional downloaded 8-lang Indonesian+English Sherpa-ONNX Zipformer +
 *   Smart EOU (or falls back to a single quiet 1-shot SpeechRecognizer capture if the 340 MB
 *   pack isn't downloaded yet) -> delivers text via [onMcpTextCommand] to Windows LAN Bridge.
 */
class SherpaVoiceEngine(
    private val context: Context,
    private val modelManager: OfflineModelManager,
    private val onWakeStarted: (partialHint: String) -> Unit,
    private val onWakePartialUpdate: (partialText: String) -> Unit,
    private val onWakeAudioReady: (pcm16k: ByteArray) -> Unit,
    private val onMcpTextCommand: (text: String) -> Unit,
    private val onLevel: (Float) -> Unit,
    private val onStatus: (String) -> Unit,
) {
    private val running = AtomicBoolean(false)
    private var workerThread: Thread? = null
    private val mainHandler = Handler(Looper.getMainLooper())
    private var oneShotSr: SpeechRecognizer? = null

    @Volatile
    var mcpMode: Boolean = false

    @Volatile
    var requireWakeWord: Boolean = true

    val isRunning: Boolean
        get() = running.get()

    private var vad: Vad? = null
    private var kws: KeywordSpotter? = null
    private var sttRecognizer: OnlineRecognizer? = null
    private var sttLoadedFromPath: String? = null

    // Fallback to legacy WakeWordListener only if native ONNX fails to initialize
    private var fallbackListener: WakeWordListener? = null

    @Synchronized
    private fun ensureNativeEngines(): Boolean {
        try {
            if (vad == null) {
                val vadCfg = VadModelConfig(
                    sileroVadModelConfig = SileroVadModelConfig(
                        model = "silero_vad.onnx",
                        threshold = 0.45f,
                        minSilenceDuration = 0.25f,
                        minSpeechDuration = 0.14f,
                        windowSize = FRAME_SAMPLES,
                        maxSpeechDuration = 15.0f,
                    ),
                    sampleRate = SAMPLE_RATE,
                    numThreads = 1,
                    provider = "cpu",
                )
                vad = Vad(assetManager = context.assets, config = vadCfg)
            }
            if (kws == null) {
                val kwsCfg = KeywordSpotterConfig(
                    featConfig = FeatureConfig(sampleRate = SAMPLE_RATE, featureDim = 80),
                    modelConfig = OnlineModelConfig(
                        transducer = OnlineTransducerModelConfig(
                            encoder = "kws/encoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx",
                            decoder = "kws/decoder-epoch-12-avg-2-chunk-16-left-64.onnx",
                            joiner = "kws/joiner-epoch-12-avg-2-chunk-16-left-64.int8.onnx",
                        ),
                        tokens = "kws/tokens.txt",
                        numThreads = 2,
                        provider = "cpu",
                    ),
                    keywordsFile = "kws/keywords.txt",
                    keywordsScore = 1.8f,
                    keywordsThreshold = 0.25f,
                )
                kws = KeywordSpotter(assetManager = context.assets, config = kwsCfg)
            }
            return true
        } catch (e: Throwable) {
            onStatus("Offline engine init error (${e.message}), beralih ke fallback")
            return false
        }
    }

    @Synchronized
    private fun ensureOfflineStt(): OnlineRecognizer? {
        val paths = modelManager.sttModelPaths() ?: return null
        if (sttRecognizer != null && sttLoadedFromPath == paths.encoder) {
            return sttRecognizer
        }
        try {
            sttRecognizer?.release()
            val cfg = OnlineRecognizerConfig(
                featConfig = FeatureConfig(sampleRate = SAMPLE_RATE, featureDim = 80),
                modelConfig = OnlineModelConfig(
                    transducer = OnlineTransducerModelConfig(
                        encoder = paths.encoder,
                        decoder = paths.decoder,
                        joiner = paths.joiner,
                    ),
                    tokens = paths.tokens,
                    numThreads = 2,
                    provider = "cpu",
                ),
                decodingMethod = "greedy_search",
            )
            sttRecognizer = OnlineRecognizer(assetManager = null, config = cfg)
            sttLoadedFromPath = paths.encoder
            return sttRecognizer
        } catch (_: Throwable) {
            sttRecognizer = null
            sttLoadedFromPath = null
            return null
        }
    }

    fun start(isMcpMode: Boolean, requireWake: Boolean = true) {
        mcpMode = isMcpMode
        requireWakeWord = requireWake
        if (running.getAndSet(true)) return

        workerThread = Thread({
            if (!ensureNativeEngines()) {
                running.set(false)
                startFallbackListener()
                return@Thread
            }
            runAudioLoop()
        }, "JarvisSherpaVoice").apply {
            isDaemon = true
            start()
        }
    }

    fun stop() {
        running.set(false)
        fallbackListener?.stop()
        fallbackListener = null
        mainHandler.post { destroyOneShotSr() }
        val t = workerThread
        workerThread = null
        if (t != null && t !== Thread.currentThread()) {
            try {
                t.join(1200L)
            } catch (_: InterruptedException) {
            }
        }
        onLevel(0f)
    }

    private fun startFallbackListener() {
        val fb = WakeWordListener(
            context = context,
            onWakeStarted = onWakeStarted,
            onWakePartialUpdate = onWakePartialUpdate,
            onWakeCommandReady = { txt ->
                if (mcpMode) {
                    if (txt.isNotBlank()) onMcpTextCommand(txt)
                } else {
                    // Fallback delivers text via wake audio ready empty + partial hint
                    onWakeAudioReady(ByteArray(0))
                }
            },
            onLevel = onLevel,
            onStatus = onStatus,
        )
        fallbackListener = fb
        fb.start()
    }

    @SuppressLint("MissingPermission")
    private fun runAudioLoop() {
        val vadEngine = vad ?: return
        val kwsEngine = kws ?: return

        val minBuf = AudioRecord.getMinBufferSize(
            SAMPLE_RATE,
            AudioFormat.CHANNEL_IN_MONO,
            AudioFormat.ENCODING_PCM_16BIT,
        ).coerceAtLeast(FRAME_SAMPLES * 8)

        val recorder = try {
            AudioRecord(
                MediaRecorder.AudioSource.VOICE_RECOGNITION,
                SAMPLE_RATE,
                AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT,
                minBuf * 2,
            )
        } catch (e: Exception) {
            onStatus("Mic error: ${e.message}")
            running.set(false)
            return
        }

        if (recorder.state != AudioRecord.STATE_INITIALIZED) {
            recorder.release()
            onStatus("AudioRecord gagal diinisialisasi")
            running.set(false)
            return
        }

        val statusLabel = when {
            mcpMode && requireWakeWord -> "Offline Standby (MCP • 0 API Key) • Bilang \"Jarvis\""
            mcpMode -> "Hands-Free MCP (0 API Key) • Langsung bicara"
            else -> "Offline Standby (Silero+Sherpa) • Bilang \"Jarvis\""
        }
        onStatus(statusLabel)

        val shortBuf = ShortArray(FRAME_SAMPLES)
        val floatBuf = FloatArray(FRAME_SAMPLES)
        val byteBuf = ByteArray(FRAME_SAMPLES * 2)
        val preRollFloat = ArrayDeque<FloatArray>(PREROLL_FRAMES + 1)
        val preRollPcm = ArrayDeque<ByteArray>(PREROLL_FRAMES + 1)

        var kwsStream: OnlineStream = kwsEngine.createStream()
        var sttStream: OnlineStream? = null

        var phase = if (mcpMode && !requireWakeWord) Phase.DIRECT_MCP_LISTEN else Phase.STANDBY_KWS
        val capturedPcm = ByteArrayOutputStream()
        var postWakeElapsedMs = 0L
        var postWakeSpeechMs = 0L
        var postWakeSilenceMs = 0L
        var inMcpSpeech = false
        var lastPartial = ""

        try {
            vadEngine.reset()
            recorder.startRecording()

            while (running.get()) {
                val read = recorder.read(shortBuf, 0, FRAME_SAMPLES)
                if (read <= 0) {
                    Thread.sleep(8L)
                    continue
                }

                // Convert PCM16 -> Float32 [-1, 1] + little-endian byte copy + RMS
                var sumSq = 0.0
                val bb = ByteBuffer.wrap(byteBuf).order(ByteOrder.LITTLE_ENDIAN)
                for (i in 0 until read) {
                    val s = shortBuf[i]
                    bb.putShort(s)
                    val f = s / 32768.0f
                    floatBuf[i] = f
                    sumSq += (f * f).toDouble()
                }
                val rms = sqrt(sumSq / read).toFloat()
                onLevel((rms * 4.5f).coerceIn(0f, 1f))

                val frameFloat = if (read == FRAME_SAMPLES) floatBuf else floatBuf.copyOf(read)
                val framePcm = if (read == FRAME_SAMPLES) byteBuf.copyOf() else byteBuf.copyOf(read * 2)
                val frameMs = (read * 1000L) / SAMPLE_RATE

                vadEngine.acceptWaveform(frameFloat)
                val speaking = vadEngine.isSpeechDetected()

                when (phase) {
                    Phase.STANDBY_KWS -> {
                        if (preRollFloat.size >= PREROLL_FRAMES) preRollFloat.removeFirst()
                        preRollFloat.addLast(frameFloat.copyOf())
                        if (preRollPcm.size >= PREROLL_FRAMES) preRollPcm.removeFirst()
                        preRollPcm.addLast(framePcm)

                        kwsStream.acceptWaveform(frameFloat, SAMPLE_RATE)
                        while (kwsEngine.isReady(kwsStream)) {
                            kwsEngine.decode(kwsStream)
                        }
                        val detected = kwsEngine.getResult(kwsStream).keyword
                        if (detected.isNotEmpty()) {
                            kwsEngine.reset(kwsStream)
                            WakeWordListener.playChime(rising = true)
                            onWakeStarted("")

                            if (!mcpMode) {
                                // Gemini Live Mode: capture trailing command audio seamlessly on the SAME mic
                                capturedPcm.reset()
                                postWakeElapsedMs = 0L
                                postWakeSpeechMs = 0L
                                postWakeSilenceMs = 0L
                                vadEngine.reset()
                                phase = Phase.GEMINI_POST_WAKE_CAPTURE
                            } else {
                                // Antigravity MCP Mode (0 API Key)
                                val stt = ensureOfflineStt()
                                if (stt != null) {
                                    sttStream?.release()
                                    sttStream = stt.createStream()
                                    inMcpSpeech = false
                                    postWakeElapsedMs = 0L
                                    postWakeSilenceMs = 0L
                                    lastPartial = ""
                                    vadEngine.reset()
                                    phase = Phase.MCP_OFFLINE_STT_CAPTURE
                                } else {
                                    // Optional 340 MB STT pack not downloaded -> do 1 clean SpeechRecognizer capture
                                    recorder.stop()
                                    recorder.release()
                                    kwsStream.release()
                                    running.set(false)
                                    launchOneShotSpeechRecognizerForMcp()
                                    return
                                }
                            }
                        }
                    }

                    Phase.GEMINI_POST_WAKE_CAPTURE -> {
                        postWakeElapsedMs += frameMs
                        // Always record trailing audio after a short 120ms chime/wake-tail window
                        if (postWakeElapsedMs > 120L) {
                            capturedPcm.write(framePcm)
                        }
                        if (speaking && postWakeElapsedMs > 160L) {
                            postWakeSpeechMs += frameMs
                            postWakeSilenceMs = 0L
                        } else if (postWakeElapsedMs > 160L) {
                            postWakeSilenceMs += frameMs
                        }

                        // Case A: User only said "Jarvis" and paused -> wake immediately (<700ms)!
                        val onlyWakeWord = postWakeSpeechMs < 120L && postWakeElapsedMs >= 680L
                        // Case B: User said "Jarvis, buka YouTube" -> wait for natural ~560ms pause
                        val finishedCommand = postWakeSpeechMs >= 120L && postWakeSilenceMs >= 560L
                        // Case C: Hard cap so it hands over to live streaming smoothly
                        val hitCap = postWakeElapsedMs >= 4600L

                        if (onlyWakeWord || finishedCommand || hitCap) {
                            val finalAudio = if (postWakeSpeechMs >= 120L) {
                                capturedPcm.toByteArray()
                            } else {
                                ByteArray(0)
                            }
                            running.set(false)
                            recorder.stop()
                            recorder.release()
                            kwsStream.release()
                            onLevel(0f)
                            onWakeAudioReady(finalAudio)
                            return
                        }
                    }

                    Phase.MCP_OFFLINE_STT_CAPTURE -> {
                        val stt = sttRecognizer
                        val s = sttStream
                        if (stt == null || s == null) {
                            phase = Phase.STANDBY_KWS
                            continue
                        }
                        postWakeElapsedMs += frameMs
                        s.acceptWaveform(frameFloat, SAMPLE_RATE)
                        while (stt.isReady(s)) {
                            stt.decode(s)
                        }
                        val partial = normalizeZipformerText(stt.getResult(s).text)
                        if (partial.isNotEmpty() && partial != lastPartial) {
                            lastPartial = partial
                            inMcpSpeech = true
                            onWakePartialUpdate(partial)
                        }

                        if (speaking) {
                            inMcpSpeech = true
                            postWakeSilenceMs = 0L
                        } else {
                            postWakeSilenceMs += frameMs
                        }

                        val eouMs = estimateEouSilenceMs(lastPartial)
                        val done = (inMcpSpeech && postWakeSilenceMs >= eouMs) ||
                            (!inMcpSpeech && postWakeElapsedMs >= 3200L) ||
                            postWakeElapsedMs >= 9500L

                        if (done) {
                            s.acceptWaveform(FloatArray(2240), SAMPLE_RATE)
                            s.inputFinished()
                            while (stt.isReady(s)) {
                                stt.decode(s)
                            }
                            val finalText = normalizeZipformerText(stt.getResult(s).text)
                                .ifBlank { lastPartial }
                            s.release()
                            sttStream = null
                            inMcpSpeech = false
                            lastPartial = ""
                            vadEngine.reset()
                            phase = if (requireWakeWord) Phase.STANDBY_KWS else Phase.DIRECT_MCP_LISTEN
                            if (finalText.isNotBlank()) {
                                onMcpTextCommand(finalText)
                            } else {
                                onStatus(statusLabel)
                            }
                        }
                    }

                    Phase.DIRECT_MCP_LISTEN -> {
                        val stt = ensureOfflineStt()
                        if (stt == null) {
                            // No offline STT pack yet -> require wake word or 1-shot SR
                            phase = Phase.STANDBY_KWS
                            continue
                        }
                        if (speaking) {
                            postWakeSilenceMs = 0L
                            if (!inMcpSpeech) {
                                inMcpSpeech = true
                                sttStream?.release()
                                sttStream = stt.createStream()
                                lastPartial = ""
                                while (preRollFloat.isNotEmpty()) {
                                    sttStream?.acceptWaveform(preRollFloat.removeFirst(), SAMPLE_RATE)
                                }
                                onWakeStarted("")
                            }
                            sttStream?.let { s ->
                                s.acceptWaveform(frameFloat, SAMPLE_RATE)
                                while (stt.isReady(s)) stt.decode(s)
                                val partial = normalizeZipformerText(stt.getResult(s).text)
                                if (partial.isNotEmpty() && partial != lastPartial) {
                                    lastPartial = partial
                                    onWakePartialUpdate(partial)
                                }
                            }
                        } else if (!inMcpSpeech) {
                            if (preRollFloat.size >= PREROLL_FRAMES) preRollFloat.removeFirst()
                            preRollFloat.addLast(frameFloat.copyOf())
                        } else {
                            postWakeSilenceMs += frameMs
                            sttStream?.let { s ->
                                s.acceptWaveform(frameFloat, SAMPLE_RATE)
                                while (stt.isReady(s)) stt.decode(s)
                            }
                            val eouMs = estimateEouSilenceMs(lastPartial)
                            if (postWakeSilenceMs >= eouMs) {
                                val s = sttStream
                                var finalText = lastPartial
                                if (s != null) {
                                    s.acceptWaveform(FloatArray(2240), SAMPLE_RATE)
                                    s.inputFinished()
                                    while (stt.isReady(s)) stt.decode(s)
                                    finalText = normalizeZipformerText(stt.getResult(s).text)
                                        .ifBlank { lastPartial }
                                    s.release()
                                }
                                sttStream = null
                                inMcpSpeech = false
                                postWakeSilenceMs = 0L
                                lastPartial = ""
                                vadEngine.reset()
                                if (finalText.isNotBlank()) {
                                    onMcpTextCommand(finalText)
                                }
                            }
                        }
                    }
                }
            }
        } catch (e: Exception) {
            if (running.get()) {
                onStatus("Voice loop error: ${e.message}")
            }
        } finally {
            try {
                recorder.stop()
            } catch (_: Exception) {
            }
            try {
                recorder.release()
            } catch (_: Exception) {
            }
            try {
                kwsStream.release()
            } catch (_: Exception) {
            }
            try {
                sttStream?.release()
            } catch (_: Exception) {
            }
            onLevel(0f)
        }
    }

    /**
     * Used ONLY in Antigravity MCP mode when the optional 340 MB offline STT pack isn't downloaded
     * yet: after offline Sherpa KWS hears "Jarvis", captures a single Indonesian/English phrase
     * cleanly and resumes offline Sherpa Standby immediately.
     */
    private fun launchOneShotSpeechRecognizerForMcp() {
        mainHandler.post {
            destroyOneShotSr()
            if (!SpeechRecognizer.isRecognitionAvailable(context)) {
                onStatus("Download Offline STT Pack di Settings untuk voice MCP")
                return@post
            }
            val sr = SpeechRecognizer.createSpeechRecognizer(context)
            oneShotSr = sr
            var dispatched = false

            fun finishAndResume(text: String) {
                if (dispatched) return
                dispatched = true
                destroyOneShotSr()
                if (text.isNotBlank()) {
                    onMcpTextCommand(text.trim())
                }
                // Resume offline Sherpa KWS standby for next wake word
                mainHandler.postDelayed({
                    if (mcpMode) {
                        start(isMcpMode = true, requireWake = requireWakeWord)
                    }
                }, 250L)
            }

            sr.setRecognitionListener(object : RecognitionListener {
                override fun onReadyForSpeech(params: Bundle?) {}
                override fun onBeginningOfSpeech() {}
                override fun onRmsChanged(rmsdB: Float) {
                    onLevel(((rmsdB + 2f) / 12f).coerceIn(0f, 1f))
                }
                override fun onBufferReceived(buffer: ByteArray?) {}
                override fun onEndOfSpeech() { onLevel(0f) }
                override fun onError(error: Int) { finishAndResume("") }
                override fun onResults(results: Bundle?) {
                    val best = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull().orEmpty()
                    finishAndResume(best)
                }
                override fun onPartialResults(partialResults: Bundle?) {
                    val best = partialResults?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull().orEmpty()
                    if (best.isNotBlank()) onWakePartialUpdate(best)
                }
                override fun onEvent(eventType: Int, params: Bundle?) {}
            })

            val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
                putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                putExtra(RecognizerIntent.EXTRA_LANGUAGE, "id-ID")
                putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
                putExtra(RecognizerIntent.EXTRA_SPEECH_INPUT_COMPLETE_SILENCE_LENGTH_MILLIS, 900L)
                putExtra(RecognizerIntent.EXTRA_CALLING_PACKAGE, context.packageName)
            }
            try {
                sr.startListening(intent)
            } catch (_: Exception) {
                finishAndResume("")
            }
        }
    }

    private fun destroyOneShotSr() {
        try {
            oneShotSr?.stopListening()
            oneShotSr?.cancel()
            oneShotSr?.destroy()
        } catch (_: Exception) {
        }
        oneShotSr = null
    }

    private enum class Phase {
        STANDBY_KWS,
        GEMINI_POST_WAKE_CAPTURE,
        MCP_OFFLINE_STT_CAPTURE,
        DIRECT_MCP_LISTEN,
    }

    companion object {
        private const val SAMPLE_RATE = 16000
        private const val FRAME_SAMPLES = 512 // 32 ms native Silero VAD window
        private const val PREROLL_FRAMES = 8  // ~256 ms pre-roll

        private val INCOMPLETE_TAILS = setOf(
            "buka", "cari", "klik", "ketik", "kirim", "tolong", "coba", "terus", "lalu",
            "dan", "atau", "tapi", "yang", "di", "ke", "dari", "untuk", "buat", "sama",
            "eh", "emm", "anu", "open", "and", "then", "or", "but", "the", "to", "for", "with"
        )
        private val COMPLETE_TAILS = setOf(
            "dong", "ya", "deh", "aja", "sekarang", "langsung", "yaudah", "makasih",
            "please", "now", "thanks", "jarvis"
        )
        private val NON_LATIN_REGEX = Regex(
            "[\\u0400-\\u04FF\\u0600-\\u06FF\\u0E00-\\u0E7F\\u3040-\\u30FF\\u4E00-\\u9FFF\\uAC00-\\uD7AF]+"
        )

        fun normalizeZipformerText(raw: String): String {
            var s = NON_LATIN_REGEX.replace(raw, " ").replace(Regex("\\s+"), " ").trim()
            if (s.isEmpty()) return ""
            val letters = s.filter { it.isLetter() }
            if (letters.isNotEmpty() && letters.count { it.isUpperCase() } > letters.length * 0.7) {
                s = s.lowercase()
            }
            return s
        }

        fun estimateEouSilenceMs(partial: String): Long {
            val words = partial.trim().lowercase().trim('.', ',', '!', '?').split(Regex("\\s+"))
            val last = words.lastOrNull().orEmpty()
            return when {
                last.isEmpty() -> 600L
                last in INCOMPLETE_TAILS -> 950L
                last in COMPLETE_TAILS -> 320L
                else -> 580L
            }
        }
    }
}
