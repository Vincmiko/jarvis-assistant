package com.jarvis.assistant.live

import android.content.Context
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import okhttp3.OkHttpClient
import okhttp3.Request
import java.io.File
import java.io.FileOutputStream
import java.util.concurrent.TimeUnit

data class SttModelPaths(
    val encoder: String,
    val decoder: String,
    val joiner: String,
    val tokens: String,
)

sealed class SttDownloadState {
    data object NotDownloaded : SttDownloadState()
    data class Downloading(val progressPct: Int, val detail: String) : SttDownloadState()
    data object Ready : SttDownloadState()
    data class Error(val message: String) : SttDownloadState()
}

/**
 * Optional 1-tap downloader for the offline 8-language Indonesian + English Streaming Zipformer
 * model (~339 MB int8) stored in app-private storage (`filesDir/models/stt`).
 *
 * Note: Silero VAD + "Jarvis" KeywordSpotter are ALREADY bundled inside the APK (~5.8 MB),
 * so offline wake word works immediately even before downloading this optional full STT pack.
 */
class OfflineModelManager(context: Context) {

    private val sttDir = File(context.filesDir, "models/stt")
    private val httpClient by lazy {
        OkHttpClient.Builder()
            .connectTimeout(20, TimeUnit.SECONDS)
            .readTimeout(60, TimeUnit.SECONDS)
            .followRedirects(true)
            .build()
    }

    private val _state = MutableStateFlow<SttDownloadState>(
        if (isSttReady()) SttDownloadState.Ready else SttDownloadState.NotDownloaded
    )
    val state: StateFlow<SttDownloadState> = _state

    private var downloadJob: Job? = null

    fun isSttReady(): Boolean = sttModelPaths() != null

    fun sttModelPaths(): SttModelPaths? {
        val enc = File(sttDir, ENCODER_FILE)
        val dec = File(sttDir, DECODER_FILE)
        val joi = File(sttDir, JOINER_FILE)
        val tok = File(sttDir, TOKENS_FILE)
        if (enc.isFile && enc.length() > 10_000_000L &&
            dec.isFile && dec.length() > 1_000_000L &&
            joi.isFile && joi.length() > 500_000L &&
            tok.isFile && tok.length() > 1024L
        ) {
            return SttModelPaths(
                encoder = enc.absolutePath,
                decoder = dec.absolutePath,
                joiner = joi.absolutePath,
                tokens = tok.absolutePath,
            )
        }
        return null
    }

    fun startDownload(scope: CoroutineScope) {
        if (downloadJob?.isActive == true) return
        if (isSttReady()) {
            _state.value = SttDownloadState.Ready
            return
        }
        downloadJob = scope.launch(Dispatchers.IO) {
            try {
                sttDir.mkdirs()
                val files = listOf(
                    TOKENS_FILE to "$HF_BASE/$TOKENS_FILE",
                    JOINER_FILE to "$HF_BASE/$JOINER_FILE",
                    DECODER_FILE to "$HF_BASE/$DECODER_FILE",
                    ENCODER_FILE to "$HF_BASE/$ENCODER_FILE",
                )
                val totalApproxBytes = 339_500_000L
                var downloadedSoFar = 0L

                for ((index, pair) in files.withIndex()) {
                    val (filename, url) = pair
                    val target = File(sttDir, filename)
                    if (target.isFile && target.length() > 1024L &&
                        (filename != ENCODER_FILE || target.length() > 10_000_000L)
                    ) {
                        downloadedSoFar += target.length()
                        continue
                    }

                    val tmp = File(sttDir, "$filename.tmp")
                    _state.value = SttDownloadState.Downloading(
                        progressPct = ((downloadedSoFar * 100L) / totalApproxBytes).toInt().coerceIn(0, 99),
                        detail = "Mengunduh (${index + 1}/${files.size}) $filename..."
                    )

                    val req = Request.Builder().url(url).build()
                    httpClient.newCall(req).execute().use { resp ->
                        if (!resp.isSuccessful) {
                            throw IllegalStateException("HTTP ${resp.code} saat mengunduh $filename")
                        }
                        val body = resp.body ?: throw IllegalStateException("Empty body for $filename")
                        val buf = ByteArray(64 * 1024)
                        var lastUiUpdate = 0L

                        body.byteStream().use { input ->
                            FileOutputStream(tmp).use { output ->
                                while (isActive) {
                                    val read = input.read(buf)
                                    if (read <= 0) break
                                    output.write(buf, 0, read)
                                    downloadedSoFar += read
                                    val now = System.currentTimeMillis()
                                    if (now - lastUiUpdate > 300L) {
                                        lastUiUpdate = now
                                        val pct = ((downloadedSoFar * 100L) / totalApproxBytes)
                                            .toInt().coerceIn(1, 99)
                                        val mb = downloadedSoFar / (1024f * 1024f)
                                        _state.value = SttDownloadState.Downloading(
                                            progressPct = pct,
                                            detail = String.format("Mengunduh pack offline ID+EN: %.0f / 340 MB (%d%%)", mb, pct)
                                        )
                                    }
                                }
                            }
                        }
                    }

                    if (!isActive) {
                        tmp.delete()
                        _state.value = SttDownloadState.NotDownloaded
                        return@launch
                    }
                    if (target.exists()) target.delete()
                    if (!tmp.renameTo(target)) {
                        throw IllegalStateException("Gagal menyimpan $filename")
                    }
                }

                _state.value = if (isSttReady()) {
                    SttDownloadState.Ready
                } else {
                    SttDownloadState.Error("File model tidak lengkap.")
                }
            } catch (e: Exception) {
                _state.value = SttDownloadState.Error(e.message ?: "Download gagal")
            }
        }
    }

    fun deleteModels() {
        downloadJob?.cancel()
        downloadJob = null
        sttDir.deleteRecursively()
        _state.value = SttDownloadState.NotDownloaded
    }

    companion object {
        private const val HF_BASE =
            "https://huggingface.co/csukuangfj/sherpa-onnx-streaming-zipformer-ar_en_id_ja_ru_th_vi_zh-2025-02-10/resolve/main"
        private const val TOKENS_FILE = "tokens.txt"
        private const val JOINER_FILE = "joiner-epoch-75-avg-11-chunk-16-left-128.int8.onnx"
        private const val DECODER_FILE = "decoder-epoch-75-avg-11-chunk-16-left-128.onnx"
        private const val ENCODER_FILE = "encoder-epoch-75-avg-11-chunk-16-left-128.int8.onnx"
    }
}
