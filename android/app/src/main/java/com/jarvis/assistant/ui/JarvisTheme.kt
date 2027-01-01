package com.jarvis.assistant.ui

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

val JarvisBg = Color(0xFF060B14)
val JarvisSurface = Color(0xFF0B1424)
val JarvisBorder = Color(0xFF173A5E)
val JarvisCyan = Color(0xFF38E8FF)
val JarvisAmber = Color(0xFFFFB838)
val JarvisRed = Color(0xFFFF4D6D)
val JarvisText = Color(0xFFDFF6FF)
val JarvisMuted = Color(0xFF7EA8C7)

private val JarvisColorScheme = darkColorScheme(
    primary = JarvisCyan,
    onPrimary = Color(0xFF031520),
    secondary = JarvisAmber,
    error = JarvisRed,
    background = JarvisBg,
    surface = JarvisSurface,
    onBackground = JarvisText,
    onSurface = JarvisText,
)

@Composable
fun JarvisTheme(content: @Composable () -> Unit) {
    MaterialTheme(
        colorScheme = JarvisColorScheme,
        content = content
    )
}
