package com.jarvis.assistant.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.jarvis.assistant.data.JarvisConfig
import com.jarvis.assistant.live.OfflineModelManager
import com.jarvis.assistant.live.SttDownloadState

@Composable
fun SettingsDialog(
    config: JarvisConfig,
    modelManager: OfflineModelManager,
    onDownloadSttPack: () -> Unit,
    onDeleteSttPack: () -> Unit,
    onDismiss: () -> Unit,
    onSave: (backendMode: String, apiKey: String, voice: String, pcHost: String, pcPort: Int, pcPin: String) -> Unit,
    onOpenAccessibilitySettings: () -> Unit,
) {
    var backendMode by remember { mutableStateOf(config.backendMode) }
    var apiKey by remember { mutableStateOf(config.apiKey) }
    var voice by remember { mutableStateOf(config.voice) }
    var pcHost by remember { mutableStateOf(config.pcBridgeHost) }
    var pcPort by remember { mutableStateOf(config.pcBridgePort.toString()) }
    var pcPin by remember { mutableStateOf(config.pcBridgePin) }
    val sttState by modelManager.state.collectAsState()

    val isMcp = backendMode == JarvisConfig.MODE_ANTIGRAVITY_MCP

    AlertDialog(
        onDismissRequest = onDismiss,
        containerColor = JarvisSurface,
        title = {
            Text(
                text = "J.A.R.V.I.S. v2.0 SETTINGS",
                color = JarvisCyan,
                fontWeight = FontWeight.Bold,
                letterSpacing = 2.sp
            )
        },
        text = {
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(10.dp)
            ) {
                Text(
                    text = "AI ENGINE MODE",
                    color = JarvisCyan,
                    fontSize = 12.sp,
                    fontWeight = FontWeight.SemiBold
                )
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    OutlinedButton(
                        onClick = { backendMode = JarvisConfig.MODE_GEMINI_LIVE },
                        modifier = Modifier.weight(1f),
                        border = BorderStroke(
                            1.5.dp,
                            if (!isMcp) JarvisCyan else JarvisBorder
                        ),
                        colors = ButtonDefaults.outlinedButtonColors(
                            containerColor = if (!isMcp) Color(0xFF0A2E3D) else Color.Transparent
                        )
                    ) {
                        Text(
                            text = "Gemini Live\n(Free Tier)",
                            color = if (!isMcp) JarvisCyan else JarvisMuted,
                            fontSize = 11.sp,
                            fontWeight = FontWeight.SemiBold
                        )
                    }
                    OutlinedButton(
                        onClick = { backendMode = JarvisConfig.MODE_ANTIGRAVITY_MCP },
                        modifier = Modifier.weight(1f),
                        border = BorderStroke(
                            1.5.dp,
                            if (isMcp) Color(0xFF2DD4A8) else JarvisBorder
                        ),
                        colors = ButtonDefaults.outlinedButtonColors(
                            containerColor = if (isMcp) Color(0xFF072B24) else Color.Transparent
                        )
                    ) {
                        Text(
                            text = "Antigravity MCP\n(0 API Key)",
                            color = if (isMcp) Color(0xFF2DD4A8) else JarvisMuted,
                            fontSize = 11.sp,
                            fontWeight = FontWeight.SemiBold
                        )
                    }
                }

                if (!isMcp) {
                    OutlinedTextField(
                        value = apiKey,
                        onValueChange = { apiKey = it },
                        label = { Text("Gemini API Key (Free Tier Rp 0)") },
                        visualTransformation = PasswordVisualTransformation(),
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth()
                    )
                    Text(
                        text = "Gratis tanpa kartu kredit: buat API Key di aistudio.google.com/api-keys (tidak perlu bayar Prepay).",
                        color = JarvisMuted,
                        fontSize = 11.sp
                    )
                    OutlinedTextField(
                        value = voice,
                        onValueChange = { voice = it },
                        label = { Text("Voice (Fola, Puck, Charon, Kore, Fenrir)") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth()
                    )
                } else {
                    Text(
                        text = "Mode Antigravity MCP memakai kuota Antigravity di laptop Windows (0 API Key!). Sambungkan PC LAN Bridge di bawah dan pastikan J.A.R.V.I.S. Windows + Antigravity aktif.",
                        color = Color(0xFF79F2C0),
                        fontSize = 11.sp
                    )
                }

                Spacer(Modifier.height(4.dp))
                Text(
                    text = if (isMcp) "WINDOWS PC LAN BRIDGE (WAJIB UNTUK MCP)" else "WINDOWS PC LAN BRIDGE (OPSIONAL)",
                    color = JarvisCyan,
                    fontSize = 12.sp,
                    fontWeight = FontWeight.SemiBold
                )
                OutlinedTextField(
                    value = pcHost,
                    onValueChange = { pcHost = it },
                    label = { Text("Windows PC LAN IP (contoh: 192.168.1.12)") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth()
                )
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedTextField(
                        value = pcPort,
                        onValueChange = { pcPort = it },
                        label = { Text("Port") },
                        singleLine = true,
                        modifier = Modifier.weight(1f)
                    )
                    OutlinedTextField(
                        value = pcPin,
                        onValueChange = { pcPin = it },
                        label = { Text("6-Digit PIN") },
                        singleLine = true,
                        modifier = Modifier.weight(1.4f)
                    )
                }

                Spacer(Modifier.height(4.dp))
                Text(
                    text = "OFFLINE VOICE ENGINE (SILERO + SHERPA-ONNX)",
                    color = JarvisCyan,
                    fontSize = 12.sp,
                    fontWeight = FontWeight.SemiBold
                )
                Surface(
                    shape = RoundedCornerShape(10.dp),
                    color = Color(0xFF071322),
                    border = BorderStroke(1.dp, JarvisBorder),
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Column(
                        modifier = Modifier.padding(10.dp),
                        verticalArrangement = Arrangement.spacedBy(6.dp)
                    ) {
                        Text(
                            text = "Wake Word \"Jarvis\" + Silero VAD: AKTIF OFFLINE (tertanam di APK, 0 beep!)",
                            color = Color(0xFF2DD4A8),
                            fontSize = 11.sp,
                            fontWeight = FontWeight.SemiBold
                        )
                        when (val st = sttState) {
                            is SttDownloadState.NotDownloaded -> {
                                Text(
                                    text = "Opsional untuk mode Antigravity MCP: download pack STT Bahasa Indonesia + Inggris 100% offline (~340 MB).",
                                    color = JarvisMuted,
                                    fontSize = 11.sp
                                )
                                OutlinedButton(
                                    onClick = onDownloadSttPack,
                                    modifier = Modifier.fillMaxWidth()
                                ) {
                                    Text("Download Pack Offline ID+EN (340 MB)", fontSize = 12.sp)
                                }
                            }
                            is SttDownloadState.Downloading -> {
                                Text(text = st.detail, color = JarvisCyan, fontSize = 11.sp)
                                LinearProgressIndicator(
                                    progress = { st.progressPct / 100f },
                                    modifier = Modifier.fillMaxWidth(),
                                    color = JarvisCyan
                                )
                            }
                            is SttDownloadState.Ready -> {
                                Text(
                                    text = "Pack Offline ID+EN Zipformer: SIAP (100% tanpa internet untuk transkrip MCP)",
                                    color = JarvisCyan,
                                    fontSize = 11.sp
                                )
                                TextButton(onClick = onDeleteSttPack) {
                                    Text("Hapus Pack 340 MB", color = JarvisAmber, fontSize = 11.sp)
                                }
                            }
                            is SttDownloadState.Error -> {
                                Text(text = "Error: ${st.message}", color = JarvisRed, fontSize = 11.sp)
                                OutlinedButton(
                                    onClick = onDownloadSttPack,
                                    modifier = Modifier.fillMaxWidth()
                                ) {
                                    Text("Coba Download Lagi", fontSize = 12.sp)
                                }
                            }
                        }
                    }
                }

                Spacer(Modifier.height(4.dp))
                OutlinedButton(
                    onClick = onOpenAccessibilitySettings,
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Text("Aktifkan Accessibility Control di Android")
                }
            }
        },
        confirmButton = {
            Button(
                onClick = {
                    val portInt = pcPort.toIntOrNull() ?: 8765
                    onSave(backendMode, apiKey, voice, pcHost, portInt, pcPin)
                }
            ) {
                Text("Simpan")
            }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) {
                Text("Batal", color = JarvisMuted)
            }
        }
    )
}
