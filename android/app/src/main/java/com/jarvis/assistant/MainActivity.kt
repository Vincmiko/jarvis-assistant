package com.jarvis.assistant

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.core.content.ContextCompat
import com.jarvis.assistant.data.JarvisConnectionState
import com.jarvis.assistant.service.JarvisForegroundService
import com.jarvis.assistant.ui.JarvisScreen
import com.jarvis.assistant.ui.JarvisTheme

class MainActivity : ComponentActivity() {

    private var pendingStartAction: (() -> Unit)? = null

    private val permissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions()
    ) { results ->
        val micGranted = results[Manifest.permission.RECORD_AUDIO] == true ||
            ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
        if (micGranted) {
            pendingStartAction?.invoke()
        }
        pendingStartAction = null
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val app = application as JarvisApp

        setContent {
            JarvisTheme {
                JarvisScreen(
                    app = app,
                    onToggleVoiceLink = { toggleVoiceLink(app) },
                    onEmergencyStop = {
                        val intent = Intent(this, JarvisForegroundService::class.java)
                            .setAction(JarvisForegroundService.ACTION_EMERGENCY_STOP)
                        startService(intent)
                    },
                    onOpenAccessibilitySettings = {
                        startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS))
                    }
                )
            }
        }
    }

    private fun toggleVoiceLink(app: JarvisApp) {
        if (app.config.isMcpMode) {
            when (app.liveClient.state.value) {
                JarvisConnectionState.OFFLINE, JarvisConnectionState.ERROR -> {
                    ensureMicAndStart { JarvisForegroundService.startStandby(this) }
                }
                else -> {
                    JarvisForegroundService.stopService(this)
                }
            }
            return
        }

        when (app.liveClient.state.value) {
            JarvisConnectionState.STANDBY -> {
                // Tapping Arc Reactor while in Standby wakes J.A.R.V.I.S. immediately
                JarvisForegroundService.wakeNow(this)
            }
            JarvisConnectionState.OFFLINE, JarvisConnectionState.ERROR -> {
                val startAction: () -> Unit = {
                    if (app.config.wakeWordEnabled) {
                        JarvisForegroundService.startStandby(this)
                    } else {
                        JarvisForegroundService.wakeNow(this)
                    }
                }
                ensureMicAndStart(startAction)
            }
            else -> {
                // Currently Online/Speaking/Acting -> return to Standby if Wake Word ON, else stop
                if (app.config.wakeWordEnabled) {
                    JarvisForegroundService.startStandby(this)
                } else {
                    JarvisForegroundService.stopService(this)
                }
            }
        }
    }

    private fun ensureMicAndStart(action: () -> Unit) {
        val needed = mutableListOf<String>()
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            needed.add(Manifest.permission.RECORD_AUDIO)
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
            ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) {
            needed.add(Manifest.permission.POST_NOTIFICATIONS)
        }

        if (needed.isNotEmpty()) {
            pendingStartAction = action
            permissionLauncher.launch(needed.toTypedArray())
        } else {
            action()
        }
    }
}
