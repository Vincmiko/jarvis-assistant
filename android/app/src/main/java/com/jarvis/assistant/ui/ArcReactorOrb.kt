package com.jarvis.assistant.ui

import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.size
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.unit.dp
import com.jarvis.assistant.data.JarvisConnectionState
import kotlin.math.max

@Composable
fun ArcReactorOrb(
    state: JarvisConnectionState,
    micLevel: Float,
    speakerLevel: Float,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val transition = rememberInfiniteTransition(label = "reactor")
    val angle by transition.animateFloat(
        initialValue = 0f,
        targetValue = 360f,
        animationSpec = infiniteRepeatable(
            animation = tween(durationMillis = 6000, easing = LinearEasing),
            repeatMode = RepeatMode.Restart
        ),
        label = "angle"
    )

    val primary = when (state) {
        JarvisConnectionState.ACTING -> JarvisAmber
        JarvisConnectionState.ONLINE, JarvisConnectionState.SPEAKING -> JarvisCyan
        JarvisConnectionState.STANDBY -> Color(0xFF2DD4A8)
        JarvisConnectionState.CONNECTING -> Color(0xFF7CB8FF)
        JarvisConnectionState.ERROR -> JarvisRed
        JarvisConnectionState.OFFLINE -> Color(0xFF4A7294)
    }

    val energy = max(micLevel, speakerLevel).coerceIn(0f, 1f)

    Canvas(
        modifier = modifier
            .size(185.dp)
            .clickable(
                indication = null,
                interactionSource = remember { MutableInteractionSource() },
                onClick = onClick
            )
    ) {
        val cx = size.width / 2f
        val cy = size.height / 2f
        val baseR = size.minDimension * 0.34f
        val pulseR = baseR * (1f + energy * 0.25f)

        // Outer radial glow
        drawCircle(
            brush = Brush.radialGradient(
                colors = listOf(primary.copy(alpha = 0.45f), Color.Transparent),
                center = Offset(cx, cy),
                radius = pulseR * 1.55f
            ),
            radius = pulseR * 1.55f,
            center = Offset(cx, cy)
        )

        // Outer 6-segment rotating arc
        val outerR = baseR * 1.15f
        for (i in 0 until 6) {
            drawArc(
                color = primary,
                startAngle = angle + i * 60f,
                sweepAngle = 38f,
                useCenter = false,
                topLeft = Offset(cx - outerR, cy - outerR),
                size = Size(outerR * 2f, outerR * 2f),
                style = Stroke(width = 7f, cap = StrokeCap.Round)
            )
        }

        // Inner counter-rotating 4-segment arc
        val innerR = baseR * 0.78f
        for (i in 0 until 4) {
            drawArc(
                color = primary.copy(alpha = 0.85f),
                startAngle = -angle * 1.5f + i * 90f,
                sweepAngle = 52f,
                useCenter = false,
                topLeft = Offset(cx - innerR, cy - innerR),
                size = Size(innerR * 2f, innerR * 2f),
                style = Stroke(width = 4.5f, cap = StrokeCap.Round)
            )
        }

        // Core plasma orb
        val coreR = baseR * (0.42f + energy * 0.18f)
        drawCircle(
            brush = Brush.radialGradient(
                colors = listOf(Color(0xFFEBFCFF), primary, primary.copy(alpha = 0.15f)),
                center = Offset(cx, cy),
                radius = coreR
            ),
            radius = coreR,
            center = Offset(cx, cy)
        )
    }
}
