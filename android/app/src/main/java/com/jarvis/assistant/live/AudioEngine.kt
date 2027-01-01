package com.jarvis.assistant.live

import android.annotation.SuppressLint
import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.AudioTrack
import android.media.MediaRecorder
import android.media.audiofx.AcousticEchoCanceler
import android.media.audiofx.NoiseSuppressor
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import java.util.concurrent.LinkedBlockingQueue
import kotlin.math.min
import kotlin.math.sqrt

/**
 * Bidirectional low-latency PCM audio engine for Gemini Live API:
 * - Mic capture: 16 kHz, 16-bit LE mono PCM with hardware AEC & Noise Suppressor
 * - Speaker playback: 24 kHz, 16-bit LE mono PCM with instant barge-in flush
 */
class AudioEngine(
    private val scope: CoroutineScope,
    private val onMicChunk: (ByteArray) -> Unit,
    private val onMicLevel: (Float) -> Unit,
    private val onSpeakerLevel: (Float) -> Unit,
) {
    companion object {
        const val INPUT_SAMPLE_RATE = 16000
        const val OUTPUT_SAMPLE_RATE = 24000
        private const val CHUNK_BYTES = 3200 // 100 ms of 16 kHz 16-bit mono PCM
    }

    @Volatile
    var isMuted: Boolean = false

    @Volatile
    private var running: Boolean = false

    @Volatile
    private var lastAudioWriteMs: Long = 0L

    private var recordJob: Job? = null
    private var playJob: Job? = null
    private var audioRecord: AudioRecord? = null
    private var audioTrack: AudioTrack? = null
    private var aec: AcousticEchoCanceler? = null
    private var noiseSuppressor: NoiseSuppressor? = null
    private val playbackQueue = LinkedBlockingQueue<ByteArray>(256)

    fun isActivelyPlaying(): Boolean {
        if (!running) return false
        return playbackQueue.isNotEmpty() || (System.currentTimeMillis() - lastAudioWriteMs) < 550L
    }

    @SuppressLint("MissingPermission")
    fun start() {
        if (running) return
        running = true
        playbackQueue.clear()

        val minRecBuf = AudioRecord.getMinBufferSize(
            INPUT_SAMPLE_RATE,
            AudioFormat.CHANNEL_IN_MONO,
            AudioFormat.ENCODING_PCM_16BIT
        ).coerceAtLeast(CHUNK_BYTES * 2)

        val recorder = AudioRecord(
            MediaRecorder.AudioSource.VOICE_COMMUNICATION,
            INPUT_SAMPLE_RATE,
            AudioFormat.CHANNEL_IN_MONO,
            AudioFormat.ENCODING_PCM_16BIT,
            minRecBuf
        )
        audioRecord = recorder

        if (AcousticEchoCanceler.isAvailable()) {
            aec = AcousticEchoCanceler.create(recorder.audioSessionId)?.apply { enabled = true }
        }
        if (NoiseSuppressor.isAvailable()) {
            noiseSuppressor = NoiseSuppressor.create(recorder.audioSessionId)?.apply { enabled = true }
        }

        val minPlayBuf = AudioTrack.getMinBufferSize(
            OUTPUT_SAMPLE_RATE,
            AudioFormat.CHANNEL_OUT_MONO,
            AudioFormat.ENCODING_PCM_16BIT
        ).coerceAtLeast(4800)

        val track = AudioTrack.Builder()
            .setAudioAttributes(
                AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_MEDIA)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                    .build()
            )
            .setAudioFormat(
                AudioFormat.Builder()
                    .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                    .setSampleRate(OUTPUT_SAMPLE_RATE)
                    .setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
                    .build()
            )
            .setBufferSizeInBytes(minPlayBuf * 2)
            .setTransferMode(AudioTrack.MODE_STREAM)
            .build()
        audioTrack = track

        recorder.startRecording()
        track.play()

        recordJob = scope.launch(Dispatchers.IO) {
            val buf = ByteArray(CHUNK_BYTES)
            while (isActive && running) {
                val read = recorder.read(buf, 0, buf.size)
                if (read > 0) {
                    if (isMuted) {
                        onMicLevel(0f)
                        continue
                    }
                    val copy = buf.copyOf(read)
                    onMicLevel(computeRmsLevel(copy, 5.5f))
                    onMicChunk(copy)
                }
            }
        }

        playJob = scope.launch(Dispatchers.IO) {
            while (isActive && running) {
                val chunk = try {
                    playbackQueue.take()
                } catch (_: InterruptedException) {
                    break
                }
                if (!running) break
                if (chunk.isEmpty()) {
                    onSpeakerLevel(0f)
                    continue
                }
                lastAudioWriteMs = System.currentTimeMillis()
                onSpeakerLevel(computeRmsLevel(chunk, 4.5f))
                try {
                    track.write(chunk, 0, chunk.size)
                    lastAudioWriteMs = System.currentTimeMillis()
                } catch (_: Exception) {
                }
                if (playbackQueue.isEmpty()) {
                    onSpeakerLevel(0f)
                }
            }
        }
    }

    fun enqueuePlayback(pcm24k: ByteArray) {
        if (!running || pcm24k.isEmpty()) return
        if (pcm24k.size <= 4 && pcm24k.all { it.toInt() == 0 }) return
        if (!playbackQueue.offer(pcm24k)) {
            playbackQueue.poll()
            playbackQueue.offer(pcm24k)
        }
    }

    fun flushPlayback() {
        playbackQueue.clear()
        try {
            audioTrack?.let {
                it.pause()
                it.flush()
                it.play()
            }
        } catch (_: Exception) {
        }
        onSpeakerLevel(0f)
    }

    fun stop() {
        running = false
        recordJob?.cancel()
        playJob?.cancel()
        recordJob = null
        playJob = null
        playbackQueue.clear()
        playbackQueue.offer(ByteArray(0))

        try { aec?.release() } catch (_: Exception) {}
        try { noiseSuppressor?.release() } catch (_: Exception) {}
        try {
            audioRecord?.stop()
            audioRecord?.release()
        } catch (_: Exception) {}
        try {
            audioTrack?.pause()
            audioTrack?.flush()
            audioTrack?.stop()
            audioTrack?.release()
        } catch (_: Exception) {}

        aec = null
        noiseSuppressor = null
        audioRecord = null
        audioTrack = null
        onMicLevel(0f)
        onSpeakerLevel(0f)
    }

    private fun computeRmsLevel(pcmLe16: ByteArray, gain: Float): Float {
        if (pcmLe16.size < 2) return 0f
        var sumSq = 0.0
        val count = pcmLe16.size / 2
        for (i in 0 until count) {
            val lo = pcmLe16[i * 2].toInt() and 0xFF
            val hi = pcmLe16[i * 2 + 1].toInt()
            val sample = (hi shl 8) or lo
            sumSq += sample.toDouble() * sample.toDouble()
        }
        val rms = sqrt(sumSq / count) / 32768.0
        return min(1f, (rms * gain).toFloat())
    }
}
