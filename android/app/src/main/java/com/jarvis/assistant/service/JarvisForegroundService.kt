package com.jarvis.assistant.service

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import androidx.core.app.NotificationCompat
import com.jarvis.assistant.JarvisApp
import com.jarvis.assistant.MainActivity

/**
 * Foreground microphone service keeping J.A.R.V.I.S. Standby ("Jarvis") and Online ("Bye Jarvis")
 * active in the background across app switches.
 */
class JarvisForegroundService : Service() {

    companion object {
        private const val CHANNEL_ID = "jarvis_live_channel"
        private const val NOTIFICATION_ID = 1001
        const val ACTION_START_STANDBY = "com.jarvis.assistant.ACTION_START_STANDBY"
        const val ACTION_WAKE_NOW = "com.jarvis.assistant.ACTION_WAKE_NOW"
        const val ACTION_STOP = "com.jarvis.assistant.ACTION_STOP"
        const val ACTION_EMERGENCY_STOP = "com.jarvis.assistant.ACTION_EMERGENCY_STOP"

        fun startStandby(context: Context) {
            dispatch(context, ACTION_START_STANDBY)
        }

        fun wakeNow(context: Context) {
            dispatch(context, ACTION_WAKE_NOW)
        }

        fun stopService(context: Context) {
            val intent = Intent(context, JarvisForegroundService::class.java).setAction(ACTION_STOP)
            context.startService(intent)
        }

        private fun dispatch(context: Context, action: String) {
            val intent = Intent(context, JarvisForegroundService::class.java).setAction(action)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                context.startForegroundService(intent)
            } else {
                context.startService(intent)
            }
        }
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val app = application as JarvisApp
        when (intent?.action) {
            ACTION_STOP -> {
                app.onNotificationUpdate = null
                app.stopAll(emergency = false)
                stopForeground(STOP_FOREGROUND_REMOVE)
                stopSelf()
                return START_NOT_STICKY
            }
            ACTION_EMERGENCY_STOP -> {
                app.onNotificationUpdate = null
                app.stopAll(emergency = true)
                stopForeground(STOP_FOREGROUND_REMOVE)
                stopSelf()
                return START_NOT_STICKY
            }
            ACTION_START_STANDBY -> {
                promoteForeground(
                    "J.A.R.V.I.S. Standby (0 Kuota API)",
                    "Bilang \"Jarvis\" untuk mengaktifkan"
                )
                app.onNotificationUpdate = { title, body -> updateNotification(title, body) }
                app.enterStandby()
            }
            else -> {
                promoteForeground(
                    "J.A.R.V.I.S. Online",
                    "Aktif • Bilang \"Bye Jarvis\" untuk tidur"
                )
                app.onNotificationUpdate = { title, body -> updateNotification(title, body) }
                app.wakeUpNow()
            }
        }
        return START_STICKY
    }

    override fun onDestroy() {
        (application as? JarvisApp)?.onNotificationUpdate = null
        super.onDestroy()
    }

    private fun promoteForeground(title: String, body: String) {
        createNotificationChannel()
        val notif = buildNotification(title, body)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            startForeground(
                NOTIFICATION_ID,
                notif,
                ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE
            )
        } else {
            startForeground(NOTIFICATION_ID, notif)
        }
    }

    private fun updateNotification(title: String, body: String) {
        val nm = getSystemService(NotificationManager::class.java)
        nm.notify(NOTIFICATION_ID, buildNotification(title, body))
    }

    private fun createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val nm = getSystemService(NotificationManager::class.java)
            val channel = NotificationChannel(
                CHANNEL_ID,
                "J.A.R.V.I.S. Voice & Standby",
                NotificationManager.IMPORTANCE_LOW
            ).apply {
                description = "Active J.A.R.V.I.S. wake word standby & voice control session"
            }
            nm.createNotificationChannel(channel)
        }
    }

    private fun buildNotification(title: String, body: String): Notification {
        val openIntent = PendingIntent.getActivity(
            this,
            0,
            Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
        )
        val stopIntent = PendingIntent.getService(
            this,
            1,
            Intent(this, JarvisForegroundService::class.java).setAction(ACTION_STOP),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
        )

        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setContentTitle(title)
            .setContentText(body)
            .setSmallIcon(android.R.drawable.ic_btn_speak_now)
            .setOngoing(true)
            .setContentIntent(openIntent)
            .addAction(android.R.drawable.ic_menu_close_clear_cancel, "STOP", stopIntent)
            .build()
    }
}
