package com.jarvis.assistant.live

import android.content.Context
import android.content.Intent
import android.media.AudioManager
import android.media.ToneGenerator
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import java.util.Locale

/**
 * Siri-style Wake Word ("Jarvis") detector using Android SpeechRecognizer.
 *
 * - Consumes ZERO Gemini API quota while waiting quietly in Standby Mode.
 * - The instant "Jarvis" is heard in partial results, fires [onWakeStarted] so the
 *   Siri overlay pops up immediately AND Gemini Live WebSocket pre-connects in parallel
 *   while the user finishes their sentence (e.g. "Jarvis, buka YouTube").
 * - Uses a fast silence short-circuit timer so both "Jarvis!" (alone) and
 *   "Jarvis, buka YouTube" (single breath) respond immediately without double-calling.
 */
class WakeWordListener(
    private val context: Context,
    private val onWakeStarted: (partialTrailing: String) -> Unit,
    private val onWakePartialUpdate: (partialTrailing: String) -> Unit,
    private val onWakeCommandReady: (finalCommand: String) -> Unit,
    private val onLevel: (Float) -> Unit,
    private val onStatus: (String) -> Unit,
) {
    private val mainHandler = Handler(Looper.getMainLooper())
    private var recognizer: SpeechRecognizer? = null

    @Volatile
    var isRunning: Boolean = false
        private set

    private var wakeDetectedInCycle = false
    private var latestTrailing = ""
    private var restartRunnable: Runnable? = null
    private var finalizeRunnable: Runnable? = null
    private var hardCapRunnable: Runnable? = null

    fun start() {
        mainHandler.post {
            if (isRunning) return@post
            if (!SpeechRecognizer.isRecognitionAvailable(context)) {
                onStatus("SpeechRecognizer tidak tersedia di HP ini (tap Arc Reactor manual)")
                return@post
            }
            isRunning = true
            wakeDetectedInCycle = false
            latestTrailing = ""
            onStatus("Standby • Bilang \"Jarvis\" kapan saja")
            startRecognitionCycle()
        }
    }

    fun stop() {
        mainHandler.post {
            isRunning = false
            wakeDetectedInCycle = false
            latestTrailing = ""
            cancelTimersLocked()
            destroyRecognizerLocked()
            onLevel(0f)
        }
    }

    private fun cancelTimersLocked() {
        restartRunnable?.let { mainHandler.removeCallbacks(it) }
        finalizeRunnable?.let { mainHandler.removeCallbacks(it) }
        hardCapRunnable?.let { mainHandler.removeCallbacks(it) }
        restartRunnable = null
        finalizeRunnable = null
        hardCapRunnable = null
    }

    private fun destroyRecognizerLocked() {
        try {
            recognizer?.stopListening()
            recognizer?.cancel()
            recognizer?.destroy()
        } catch (_: Exception) {
        }
        recognizer = null
    }

    private fun scheduleRestart(delayMs: Long) {
        if (!isRunning) return
        restartRunnable?.let { mainHandler.removeCallbacks(it) }
        val r = Runnable {
            if (isRunning && !wakeDetectedInCycle) {
                startRecognitionCycle()
            }
        }
        restartRunnable = r
        mainHandler.postDelayed(r, delayMs)
    }

    private fun scheduleFinalize(delayMs: Long) {
        finalizeRunnable?.let { mainHandler.removeCallbacks(it) }
        val r = Runnable {
            if (isRunning && wakeDetectedInCycle) {
                finalizeWakeLocked()
            }
        }
        finalizeRunnable = r
        mainHandler.postDelayed(r, delayMs)
    }

    private fun finalizeWakeLocked() {
        if (!wakeDetectedInCycle) return
        val cmd = latestTrailing.trim()
        isRunning = false
        wakeDetectedInCycle = false
        latestTrailing = ""
        cancelTimersLocked()
        destroyRecognizerLocked()
        onLevel(0f)
        onWakeCommandReady(cmd)
    }

    private fun startRecognitionCycle() {
        if (!isRunning) return
        destroyRecognizerLocked()

        val sr = try {
            SpeechRecognizer.createSpeechRecognizer(context)
        } catch (e: Exception) {
            onStatus("Wake error: ${e.message}")
            isRunning = false
            return
        }
        recognizer = sr

        sr.setRecognitionListener(object : RecognitionListener {
            override fun onReadyForSpeech(params: Bundle?) {}
            override fun onBeginningOfSpeech() {}
            override fun onRmsChanged(rmsdB: Float) {
                if (!isRunning) return
                val norm = ((rmsdB + 2f) / 12f).coerceIn(0f, 1f)
                onLevel(norm * 0.75f)
            }
            override fun onBufferReceived(buffer: ByteArray?) {}
            override fun onEndOfSpeech() {
                onLevel(0f)
                if (isRunning && wakeDetectedInCycle) {
                    // User stopped speaking after saying "Jarvis..." -> wait briefly for final result then dispatch
                    scheduleFinalize(350L)
                }
            }

            override fun onError(error: Int) {
                onLevel(0f)
                if (!isRunning) return
                if (wakeDetectedInCycle) {
                    // Already heard "Jarvis" in partial results -> hand off immediately!
                    finalizeWakeLocked()
                    return
                }
                val delay = when (error) {
                    SpeechRecognizer.ERROR_RECOGNIZER_BUSY -> 900L
                    SpeechRecognizer.ERROR_AUDIO, SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS -> 1600L
                    else -> 400L
                }
                scheduleRestart(delay)
            }

            override fun onResults(results: Bundle?) {
                if (!isRunning) return
                val matches = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                if (wakeDetectedInCycle) {
                    extractBestTrailing(matches)?.let { if (it.isNotEmpty()) latestTrailing = it }
                    finalizeWakeLocked()
                    return
                }
                val matched = findWakeMatch(matches)
                if (matched != null) {
                    wakeDetectedInCycle = true
                    latestTrailing = matched.second
                    playChime(rising = true)
                    onWakeStarted(latestTrailing)
                    finalizeWakeLocked()
                } else {
                    scheduleRestart(300L)
                }
            }

            override fun onPartialResults(partialResults: Bundle?) {
                if (!isRunning) return
                val matches = partialResults?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                if (matches.isNullOrEmpty()) return

                if (!wakeDetectedInCycle) {
                    val matched = findWakeMatch(matches)
                    if (matched != null) {
                        wakeDetectedInCycle = true
                        latestTrailing = matched.second
                        playChime(rising = true)
                        onWakeStarted(latestTrailing)

                        // Hard ceiling so capture never hangs
                        val cap = Runnable {
                            if (isRunning && wakeDetectedInCycle) finalizeWakeLocked()
                        }
                        hardCapRunnable = cap
                        mainHandler.postDelayed(cap, 6500L)

                        // Short timeout if user only said "Jarvis", slightly longer if still speaking command
                        scheduleFinalize(if (latestTrailing.isEmpty()) 750L else 950L)
                    }
                } else {
                    val updated = extractBestTrailing(matches)
                    if (updated != null && updated != latestTrailing) {
                        latestTrailing = updated
                        onWakePartialUpdate(latestTrailing)
                        scheduleFinalize(if (latestTrailing.isEmpty()) 700L else 900L)
                    }
                }
            }

            override fun onEvent(eventType: Int, params: Bundle?) {}
        })

        val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
            putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            putExtra(RecognizerIntent.EXTRA_LANGUAGE, "id-ID")
            putExtra(RecognizerIntent.EXTRA_LANGUAGE_PREFERENCE, "id-ID")
            putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
            putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 3)
            putExtra(RecognizerIntent.EXTRA_SPEECH_INPUT_COMPLETE_SILENCE_LENGTH_MILLIS, 1100L)
            putExtra(RecognizerIntent.EXTRA_SPEECH_INPUT_POSSIBLY_COMPLETE_SILENCE_LENGTH_MILLIS, 800L)
            putExtra(RecognizerIntent.EXTRA_CALLING_PACKAGE, context.packageName)
        }

        try {
            sr.startListening(intent)
        } catch (_: Exception) {
            scheduleRestart(700L)
        }
    }

    private fun findWakeMatch(matches: List<String>?): Pair<Boolean, String>? {
        if (matches.isNullOrEmpty()) return null
        for (text in matches) {
            val res = matchWakeWord(text)
            if (res.first) return res
        }
        return null
    }

    private fun extractBestTrailing(matches: List<String>?): String? {
        if (matches.isNullOrEmpty()) return null
        for (text in matches) {
            val (matched, trailing) = matchWakeWord(text)
            if (matched) return trailing
        }
        return null
    }

    companion object {
        private val WAKE_REGEXES = listOf(
            Regex("\\b(hey\\s+|hai\\s+|halo\\s+|ok\\s+|oke\\s+)?jarv[ie]s\\b", RegexOption.IGNORE_CASE),
            Regex("\\b(hey\\s+|hai\\s+|halo\\s+)?jarf[ie]s\\b", RegexOption.IGNORE_CASE),
            Regex("\\bjarvish\\b", RegexOption.IGNORE_CASE),
            Regex("\\bjarpis\\b", RegexOption.IGNORE_CASE),
        )

        private val SLEEP_REGEXES = listOf(
            Regex("\\b(bye|dadah|dada|goodbye|selamat tinggal)\\s+jarv[ie]s\\b", RegexOption.IGNORE_CASE),
            Regex("\\bjarv[ie]s\\s+(bye|tidur|sleep|off|matikan|istirahat|stop)\\b", RegexOption.IGNORE_CASE),
            Regex("\\b(bye|dadah)\\s+jarf[ie]s\\b", RegexOption.IGNORE_CASE),
            Regex("\\b(makasih|terima kasih|udah|cukup)\\s+jarv[ie]s\\b", RegexOption.IGNORE_CASE),
        )

        fun matchWakeWord(text: String): Pair<Boolean, String> {
            val cleaned = text.trim()
            if (cleaned.isEmpty()) return Pair(false, "")
            for (rx in WAKE_REGEXES) {
                val m = rx.find(cleaned)
                if (m != null) {
                    val trailing = cleaned.substring(m.range.last + 1).trim(' ', ',', '.', '!', '?', ':', ';', '-')
                    return Pair(true, trailing)
                }
            }
            return Pair(false, "")
        }

        fun matchesSleepWord(text: String): Boolean {
            val cleaned = text.trim().lowercase(Locale.getDefault())
            if (cleaned.isEmpty()) return false
            return SLEEP_REGEXES.any { it.containsMatchIn(cleaned) }
        }

        fun playChime(rising: Boolean) {
            try {
                val tg = ToneGenerator(AudioManager.STREAM_NOTIFICATION, 80)
                val tone = if (rising) ToneGenerator.TONE_PROP_BEEP2 else ToneGenerator.TONE_PROP_ACK
                tg.startTone(tone, 150)
                Handler(Looper.getMainLooper()).postDelayed({
                    try { tg.release() } catch (_: Exception) {}
                }, 260L)
            } catch (_: Exception) {
            }
        }
    }
}
