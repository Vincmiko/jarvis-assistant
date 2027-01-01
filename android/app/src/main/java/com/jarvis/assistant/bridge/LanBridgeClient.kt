package com.jarvis.assistant.bridge

import android.os.Build
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import org.json.JSONObject
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.TimeUnit

/**
 * Bidirectional WebSocket client linking the Android phone to the Windows J.A.R.V.I.S. LAN Bridge.
 */
class LanBridgeClient(
    private val scope: CoroutineScope,
    private val localExecutor: suspend (String, JSONObject) -> JSONObject,
    private val onAssistantReply: (String) -> Unit = {},
) {
    private val httpClient = OkHttpClient.Builder()
        .pingInterval(20, TimeUnit.SECONDS)
        .readTimeout(0, TimeUnit.MILLISECONDS)
        .build()

    private var webSocket: WebSocket? = null
    private val pending = ConcurrentHashMap<String, CompletableDeferred<JSONObject>>()

    private val _connected = MutableStateFlow(false)
    val connected: StateFlow<Boolean> = _connected

    private val _statusText = MutableStateFlow("PC Bridge: Not linked")
    val statusText: StateFlow<String> = _statusText

    fun connect(host: String, port: Int, pin: String) {
        disconnect()
        val cleanHost = host.trim()
        if (cleanHost.isEmpty() || pin.isBlank()) {
            _statusText.value = "PC Bridge: Host/PIN belum diisi"
            return
        }
        val url = "ws://$cleanHost:$port"
        _statusText.value = "PC Bridge: Connecting..."

        val req = Request.Builder().url(url).build()
        webSocket = httpClient.newWebSocket(req, object : WebSocketListener() {
            override fun onOpen(ws: WebSocket, response: Response) {
                val deviceName = "${Build.MANUFACTURER} ${Build.MODEL}".trim()
                val auth = JSONObject()
                    .put("type", "auth")
                    .put("pin", pin.trim())
                    .put("device", deviceName)
                ws.send(auth.toString())
            }

            override fun onMessage(ws: WebSocket, text: String) {
                try {
                    val msg = JSONObject(text)
                    when (msg.optString("type")) {
                        "auth_ok" -> {
                            _connected.value = true
                            _statusText.value = "PC Linked ($cleanHost)"
                        }
                        "auth_error" -> {
                            _connected.value = false
                            _statusText.value = "PC Bridge: PIN salah"
                            ws.close(1000, "Auth failed")
                        }
                        "tool_request" -> {
                            val reqId = msg.optString("id")
                            val tool = msg.optString("tool")
                            val args = msg.optJSONObject("args") ?: JSONObject()
                            scope.launch(Dispatchers.IO) {
                                val res = localExecutor(tool, args)
                                val reply = JSONObject()
                                    .put("type", "tool_response")
                                    .put("id", reqId)
                                    .put("result", res)
                                ws.send(reply.toString())
                            }
                        }
                        "tool_response" -> {
                            val reqId = msg.optString("id")
                            val res = msg.optJSONObject("result") ?: JSONObject().put("ok", true)
                            pending.remove(reqId)?.complete(res)
                        }
                        "assistant_reply" -> {
                            val spoken = msg.optString("text", "").trim()
                            if (spoken.isNotEmpty()) {
                                onAssistantReply(spoken)
                            }
                        }
                    }
                } catch (_: Exception) {
                }
            }

            override fun onFailure(ws: WebSocket, t: Throwable, response: Response?) {
                _connected.value = false
                _statusText.value = "PC Bridge offline: ${t.message ?: "connection error"}"
            }

            override fun onClosed(ws: WebSocket, code: Int, reason: String) {
                _connected.value = false
                _statusText.value = "PC Bridge disconnected"
            }
        })
    }

    /**
     * Relay a spoken/typed command from Android directly to the Windows Antigravity MCP inbox (0 API Key).
     */
    fun sendVoiceCommand(text: String): Boolean {
        val ws = webSocket ?: return false
        if (!_connected.value) return false
        val cleaned = text.trim()
        if (cleaned.isEmpty()) return false
        val payload = JSONObject()
            .put("type", "voice_command")
            .put("text", cleaned)
        return ws.send(payload.toString())
    }

    suspend fun callPcTool(action: String, params: JSONObject): JSONObject {
        val ws = webSocket
        if (ws == null || !_connected.value) {
            return JSONObject()
                .put("ok", false)
                .put("error", "Windows PC is not connected to the Jarvis LAN Bridge. Configure PC IP & PIN in Settings.")
        }
        val reqId = UUID.randomUUID().toString()
        val deferred = CompletableDeferred<JSONObject>()
        pending[reqId] = deferred
        val req = JSONObject()
            .put("type", "tool_request")
            .put("id", reqId)
            .put("tool", action)
            .put("args", params)
        ws.send(req.toString())
        val result = withTimeoutOrNull(18_000L) { deferred.await() }
        if (result == null) {
            pending.remove(reqId)
            return JSONObject().put("ok", false).put("error", "PC timed out executing '$action'.")
        }
        return result
    }

    fun disconnect() {
        webSocket?.close(1000, "Client disconnect")
        webSocket = null
        _connected.value = false
        _statusText.value = "PC Bridge: Not linked"
        pending.values.forEach { it.cancel() }
        pending.clear()
    }
}
