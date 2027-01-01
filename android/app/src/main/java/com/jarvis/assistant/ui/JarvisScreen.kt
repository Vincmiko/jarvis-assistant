package com.jarvis.assistant.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.Send
import androidx.compose.material.icons.filled.Mic
import androidx.compose.material.icons.filled.MicOff
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material.icons.filled.Stop
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Tab
import androidx.compose.material3.TabRow
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.jarvis.assistant.JarvisApp
import com.jarvis.assistant.control.JarvisAccessibilityService
import com.jarvis.assistant.data.JarvisConnectionState

@Composable
fun JarvisScreen(
    app: JarvisApp,
    onToggleVoiceLink: () -> Unit,
    onEmergencyStop: () -> Unit,
    onOpenAccessibilitySettings: () -> Unit,
) {
    val state by app.liveClient.state.collectAsState()
    val statusDetail by app.liveClient.statusDetail.collectAsState()
    val micLevel by app.liveClient.micLevel.collectAsState()
    val speakerLevel by app.liveClient.speakerLevel.collectAsState()
    val isMuted by app.liveClient.isMuted.collectAsState()
    val transcripts by app.liveClient.transcripts.collectAsState()
    val toolLogs by app.liveClient.toolLogs.collectAsState()
    val wakeWordEnabled by app.wakeWordEnabled.collectAsState()
    val backendMode by app.backendMode.collectAsState()
    val isMcpMode = backendMode == com.jarvis.assistant.data.JarvisConfig.MODE_ANTIGRAVITY_MCP
    val accessibilityOn by JarvisAccessibilityService.isConnected.collectAsState()
    val pcLinked by app.lanBridge.connected.collectAsState()
    val pcStatus by app.lanBridge.statusText.collectAsState()

    var showSettings by remember { mutableStateOf(false) }
    var selectedTab by remember { mutableIntStateOf(0) }
    var textCommand by remember { mutableStateOf("") }

    val transcriptListState = rememberLazyListState()
    LaunchedEffect(transcripts.size) {
        if (transcripts.isNotEmpty()) {
            transcriptListState.animateScrollToItem(transcripts.lastIndex)
        }
    }

    if (showSettings) {
        SettingsDialog(
            config = app.config,
            modelManager = app.offlineModelManager,
            onDownloadSttPack = { app.offlineModelManager.startDownload(app.appScope) },
            onDeleteSttPack = { app.offlineModelManager.deleteModels() },
            onDismiss = { showSettings = false },
            onSave = { mode, key, voice, host, port, pin ->
                app.setBackendMode(mode)
                app.config.apiKey = key
                app.config.voice = voice
                app.config.pcBridgeHost = host
                app.config.pcBridgePort = port
                app.config.pcBridgePin = pin
                if (host.isNotBlank() && pin.isNotBlank()) {
                    app.lanBridge.connect(host, port, pin)
                } else {
                    app.lanBridge.disconnect()
                }
                showSettings = false
            },
            onOpenAccessibilitySettings = {
                showSettings = false
                onOpenAccessibilitySettings()
            }
        )
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(JarvisBg)
            .imePadding()
            .padding(horizontal = 16.dp, vertical = 12.dp)
    ) {
        // Header
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween
        ) {
            Column(modifier = Modifier.weight(1f)) {
                Text(
                    text = if (isMcpMode) "J.A.R.V.I.S. • MCP" else "J.A.R.V.I.S.",
                    color = if (isMcpMode) Color(0xFF2DD4A8) else JarvisCyan,
                    fontSize = 21.sp,
                    fontWeight = FontWeight.Bold,
                    letterSpacing = 3.sp
                )
                Text(
                    text = "${state.name} • $statusDetail",
                    color = JarvisMuted,
                    fontSize = 12.sp
                )
            }
            IconButton(onClick = { showSettings = true }) {
                Icon(Icons.Default.Settings, contentDescription = "Settings", tint = JarvisCyan)
            }
        }

        Spacer(Modifier.height(10.dp))

        // Capability status pills
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.spacedBy(8.dp)
        ) {
            StatusPill(
                label = if (accessibilityOn) "Phone Control: ON" else "Enable Phone Control",
                active = accessibilityOn,
                onClick = { if (!accessibilityOn) onOpenAccessibilitySettings() },
                modifier = Modifier.weight(1f)
            )
            StatusPill(
                label = pcStatus,
                active = pcLinked,
                onClick = { showSettings = true },
                modifier = Modifier.weight(1f)
            )
        }

        var crashLog by remember { mutableStateOf(app.config.lastCrashLog) }
        if (crashLog.isNotBlank()) {
            Spacer(Modifier.height(6.dp))
            Surface(
                onClick = {
                    app.config.lastCrashLog = ""
                    crashLog = ""
                },
                modifier = Modifier.fillMaxWidth(),
                shape = RoundedCornerShape(8.dp),
                color = Color(0xFF2B0D14),
                border = BorderStroke(1.dp, JarvisRed)
            ) {
                Text(
                    text = "Last crash (tap untuk hapus): $crashLog",
                    color = Color(0xFFFFB3C0),
                    fontFamily = FontFamily.Monospace,
                    fontSize = 10.sp,
                    maxLines = 4,
                    modifier = Modifier.padding(8.dp)
                )
            }
        }

        Spacer(Modifier.height(10.dp))

        // Arc Reactor centerpiece
        Column(
            modifier = Modifier.fillMaxWidth(),
            horizontalAlignment = Alignment.CenterHorizontally
        ) {
            ArcReactorOrb(
                state = state,
                micLevel = micLevel,
                speakerLevel = speakerLevel,
                onClick = {
                    if (isMcpMode) {
                        if (app.config.pcBridgeHost.isBlank() || app.config.pcBridgePin.isBlank()) {
                            showSettings = true
                        } else {
                            onToggleVoiceLink()
                        }
                    } else if (app.config.apiKey.isBlank()) {
                        showSettings = true
                    } else {
                        onToggleVoiceLink()
                    }
                }
            )
            Spacer(Modifier.height(6.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedButton(
                    onClick = { app.setWakeWordEnabled(!wakeWordEnabled) },
                    border = BorderStroke(
                        1.dp,
                        if (wakeWordEnabled) Color(0xFF2DD4A8) else JarvisBorder
                    )
                ) {
                    Text(
                        text = if (wakeWordEnabled) "Wake \"Jarvis\": ON" else "Wake: OFF",
                        color = if (wakeWordEnabled) Color(0xFF2DD4A8) else JarvisMuted,
                        fontSize = 12.sp
                    )
                }

                OutlinedButton(
                    onClick = { app.liveClient.setMuted(!isMuted) },
                    border = BorderStroke(1.dp, if (isMuted) JarvisAmber else JarvisBorder)
                ) {
                    Icon(
                        if (isMuted) Icons.Default.MicOff else Icons.Default.Mic,
                        contentDescription = null,
                        tint = if (isMuted) JarvisAmber else JarvisCyan,
                        modifier = Modifier.size(16.dp)
                    )
                    Spacer(Modifier.width(4.dp))
                    Text(if (isMuted) "Muted" else "Mic", color = JarvisText, fontSize = 12.sp)
                }

                Button(
                    onClick = onEmergencyStop,
                    colors = ButtonDefaults.buttonColors(containerColor = Color(0xFF7A1426))
                ) {
                    Icon(Icons.Default.Stop, contentDescription = null, modifier = Modifier.size(16.dp))
                    Spacer(Modifier.width(4.dp))
                    Text("STOP", color = Color.White, fontWeight = FontWeight.Bold, fontSize = 12.sp)
                }
            }
        }

        Spacer(Modifier.height(12.dp))

        // Live Conversation & Action Feed Tabs
        Surface(
            modifier = Modifier
                .fillMaxWidth()
                .weight(1f),
            color = JarvisSurface,
            shape = RoundedCornerShape(14.dp),
            border = BorderStroke(1.dp, JarvisBorder)
        ) {
            Column(modifier = Modifier.fillMaxSize()) {
                TabRow(
                    selectedTabIndex = selectedTab,
                    containerColor = Color(0xFF08101E),
                    contentColor = JarvisCyan
                ) {
                    Tab(
                        selected = selectedTab == 0,
                        onClick = { selectedTab = 0 },
                        text = { Text("CONVERSATION") }
                    )
                    Tab(
                        selected = selectedTab == 1,
                        onClick = { selectedTab = 1 },
                        text = { Text("ACTIONS (${toolLogs.size})") }
                    )
                }

                if (selectedTab == 0) {
                    LazyColumn(
                        state = transcriptListState,
                        modifier = Modifier
                            .fillMaxSize()
                            .padding(12.dp),
                        verticalArrangement = Arrangement.spacedBy(8.dp)
                    ) {
                        if (transcripts.isEmpty()) {
                            item {
                                Text(
                                    text = if (isMcpMode) {
                                        "Mode Antigravity MCP (0 API Key) aktif.\n\n• Sambungkan Windows PC LAN Bridge di Settings.\n• Tap Arc Reactor untuk masuk Offline Standby (Silero + Sherpa-ONNX, 0 beep!).\n• Bilang \"Jarvis, buka YouTube\" atau ketik perintah di bawah -> langsung diproses kuota Antigravity & dijawab lewat suara HP!"
                                    } else {
                                        "Tap Arc Reactor sekali untuk masuk Offline Standby (Silero + Sherpa-ONNX, 0 beep, 0 kuota API).\n\n• Bilang \"Jarvis, buka YouTube\" -> overlay langsung muncul & suara aslimu langsung diproses!\n• Bilang \"Jarvis\" saja -> overlay langsung muncul & Jarvis langsung jawab \"Ya, ada apa?\"\n• Diam 10 detik atau bilang \"Bye Jarvis\" -> otomatis hilang & balik Standby"
                                    },
                                    color = JarvisMuted,
                                    fontSize = 13.sp
                                )
                            }
                        }
                        items(transcripts, key = { it.id }) { item ->
                            Column {
                                Text(
                                    text = item.speaker,
                                    color = if (item.speaker == "YOU") JarvisCyan else JarvisAmber,
                                    fontSize = 11.sp,
                                    fontWeight = FontWeight.Bold
                                )
                                Text(
                                    text = item.text,
                                    color = JarvisText,
                                    fontSize = 14.sp
                                )
                            }
                        }
                    }
                } else {
                    LazyColumn(
                        modifier = Modifier
                            .fillMaxSize()
                            .padding(12.dp),
                        verticalArrangement = Arrangement.spacedBy(6.dp)
                    ) {
                        items(toolLogs.reversed(), key = { it.id }) { log ->
                            Text(
                                text = "[${if (log.ok) "OK" else "ERR"}] ${log.toolName}: ${log.summary}",
                                color = if (log.ok) JarvisCyan else JarvisRed,
                                fontFamily = FontFamily.Monospace,
                                fontSize = 11.sp
                            )
                        }
                    }
                }
            }
        }

        Spacer(Modifier.height(10.dp))

        // Bottom text command / barge-in input
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically
        ) {
            OutlinedTextField(
                value = textCommand,
                onValueChange = { textCommand = it },
                placeholder = {
                    Text(
                        if (isMcpMode) "Ketik perintah ke Antigravity MCP..." else "Ketik perintah ke J.A.R.V.I.S...",
                        color = JarvisMuted
                    )
                },
                singleLine = true,
                modifier = Modifier.weight(1f)
            )
            Spacer(Modifier.width(8.dp))
            IconButton(
                onClick = {
                    if (textCommand.isNotBlank()) {
                        app.sendUserText(textCommand)
                        textCommand = ""
                    }
                }
            ) {
                Icon(Icons.AutoMirrored.Filled.Send, contentDescription = "Send", tint = JarvisCyan)
            }
        }
    }
}

@Composable
private fun StatusPill(
    label: String,
    active: Boolean,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
) {
    Surface(
        onClick = onClick,
        modifier = modifier,
        shape = RoundedCornerShape(10.dp),
        color = if (active) Color(0xFF0A2E3D) else Color(0xFF1A1624),
        border = BorderStroke(1.dp, if (active) JarvisCyan else JarvisAmber)
    ) {
        Text(
            text = label,
            color = if (active) JarvisCyan else JarvisAmber,
            fontSize = 11.sp,
            fontWeight = FontWeight.SemiBold,
            maxLines = 1,
            modifier = Modifier.padding(horizontal = 10.dp, vertical = 7.dp)
        )
    }
}
