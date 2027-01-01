package com.jarvis.assistant.ui

import android.animation.ValueAnimator
import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.PixelFormat
import android.graphics.RadialGradient
import android.graphics.RectF
import android.graphics.Shader
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.text.TextUtils
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.WindowManager
import android.view.animation.DecelerateInterpolator
import android.view.animation.LinearInterpolator
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import com.jarvis.assistant.control.JarvisAccessibilityService
import com.jarvis.assistant.data.JarvisConnectionState
import kotlin.math.max

/**
 * Siri-style floating bottom HUD pill that automatically pops up over ANY app
 * the millisecond the user says "Jarvis", showing a live audio-reactive glowing
 * Arc Reactor orb, live status/transcript, and a 1-tap dismiss button.
 *
 * Uses TYPE_ACCESSIBILITY_OVERLAY when JarvisAccessibilityService is active
 * (works immediately on Xiaomi HyperOS with zero extra overlay permissions),
 * falling back to TYPE_APPLICATION_OVERLAY if SYSTEM_ALERT_WINDOW is granted.
 */
class JarvisOverlayManager(
    private val appContext: Context,
    private val onDismissClicked: () -> Unit,
) {
    private val mainHandler = Handler(Looper.getMainLooper())
    private var windowManager: WindowManager? = null
    private var rootView: View? = null
    private var orbView: MiniReactorView? = null
    private var titleView: TextView? = null
    private var subtitleView: TextView? = null
    private var pillBg: GradientDrawable? = null
    private var isShowing = false

    fun show(
        state: JarvisConnectionState,
        title: String,
        subtitle: String,
    ) {
        mainHandler.post {
            if (!isShowing) {
                attachOverlayLocked()
            }
            updateLocked(state, title, subtitle)
        }
    }

    fun update(
        state: JarvisConnectionState,
        title: String,
        subtitle: String,
    ) {
        mainHandler.post {
            if (!isShowing) return@post
            updateLocked(state, title, subtitle)
        }
    }

    fun updateAudioLevels(micLevel: Float, speakerLevel: Float) {
        mainHandler.post {
            orbView?.setLevels(micLevel, speakerLevel)
        }
    }

    fun hide() {
        mainHandler.post {
            detachOverlayLocked()
        }
    }

    fun canShowOverlay(): Boolean {
        return JarvisAccessibilityService.instance != null ||
            (Build.VERSION.SDK_INT < Build.VERSION_CODES.M || Settings.canDrawOverlays(appContext))
    }

    private fun dp(value: Float): Int {
        return TypedValue.applyDimension(
            TypedValue.COMPLEX_UNIT_DIP,
            value,
            appContext.resources.displayMetrics
        ).toInt()
    }

    private fun attachOverlayLocked() {
        if (isShowing) return

        val accService = JarvisAccessibilityService.instance
        val (hostCtx, windowType) = when {
            accService != null -> Pair(accService as Context, WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY)
            Build.VERSION.SDK_INT >= Build.VERSION_CODES.O && Settings.canDrawOverlays(appContext) ->
                Pair(appContext, WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY)
            else -> return
        }

        val wm = hostCtx.getSystemService(Context.WINDOW_SERVICE) as? WindowManager ?: return
        val container = FrameLayout(hostCtx).apply {
            setPadding(dp(14f), dp(6f), dp(14f), dp(16f))
        }

        val bg = GradientDrawable().apply {
            shape = GradientDrawable.RECTANGLE
            cornerRadius = dp(28f).toFloat()
            setColor(Color.argb(242, 7, 15, 29))
            setStroke(dp(1.5f), Color.rgb(56, 232, 255))
        }
        pillBg = bg

        val pill = LinearLayout(hostCtx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            background = bg
            elevation = dp(12f).toFloat()
            setPadding(dp(12f), dp(10f), dp(12f), dp(10f))
        }

        val orb = MiniReactorView(hostCtx).apply {
            layoutParams = LinearLayout.LayoutParams(dp(44f), dp(44f))
        }
        orbView = orb
        pill.addView(orb)

        val textCol = LinearLayout(hostCtx).apply {
            orientation = LinearLayout.VERTICAL
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply {
                marginStart = dp(12f)
                marginEnd = dp(8f)
            }
        }

        val title = TextView(hostCtx).apply {
            text = "J.A.R.V.I.S."
            setTextColor(Color.rgb(56, 232, 255))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
            typeface = Typeface.DEFAULT_BOLD
            letterSpacing = 0.08f
            maxLines = 1
            ellipsize = TextUtils.TruncateAt.END
        }
        titleView = title

        val subtitle = TextView(hostCtx).apply {
            text = "Mendengarkan..."
            setTextColor(Color.rgb(225, 246, 255))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 14f)
            maxLines = 2
            ellipsize = TextUtils.TruncateAt.END
        }
        subtitleView = subtitle

        textCol.addView(title)
        textCol.addView(subtitle)
        pill.addView(textCol)

        val closeBtn = TextView(hostCtx).apply {
            text = "✕"
            gravity = Gravity.CENTER
            setTextColor(Color.rgb(160, 200, 225))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 15f)
            typeface = Typeface.DEFAULT_BOLD
            background = GradientDrawable().apply {
                shape = GradientDrawable.OVAL
                setColor(Color.argb(120, 24, 58, 92))
            }
            layoutParams = LinearLayout.LayoutParams(dp(34f), dp(34f))
            setOnClickListener { onDismissClicked() }
        }
        pill.addView(closeBtn)

        container.addView(
            pill,
            FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.WRAP_CONTENT
            )
        )

        val params = WindowManager.LayoutParams(
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.WRAP_CONTENT,
            windowType,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
                WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL or
                WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
            PixelFormat.TRANSLUCENT
        ).apply {
            gravity = Gravity.BOTTOM or Gravity.CENTER_HORIZONTAL
            y = dp(18f)
        }

        try {
            wm.addView(container, params)
            windowManager = wm
            rootView = container
            isShowing = true

            // Smooth Siri-like slide-up + fade-in entrance
            container.alpha = 0f
            container.translationY = dp(40f).toFloat()
            container.animate()
                .alpha(1f)
                .translationY(0f)
                .setDuration(210L)
                .setInterpolator(DecelerateInterpolator())
                .start()

            orb.startSpin()
        } catch (_: Exception) {
            windowManager = null
            rootView = null
            isShowing = false
        }
    }

    private fun updateLocked(
        state: JarvisConnectionState,
        title: String,
        subtitle: String,
    ) {
        val accent = when (state) {
            JarvisConnectionState.ACTING -> Color.rgb(255, 184, 56)
            JarvisConnectionState.SPEAKING -> Color.rgb(110, 245, 255)
            JarvisConnectionState.ONLINE -> Color.rgb(56, 232, 255)
            JarvisConnectionState.CONNECTING -> Color.rgb(124, 184, 255)
            JarvisConnectionState.ERROR -> Color.rgb(255, 77, 109)
            else -> Color.rgb(45, 212, 168)
        }

        titleView?.text = title
        titleView?.setTextColor(accent)
        subtitleView?.text = subtitle
        pillBg?.setStroke(dp(1.5f), accent)
        orbView?.setAccentColor(accent)
    }

    private fun detachOverlayLocked() {
        val view = rootView
        val wm = windowManager
        orbView?.stopSpin()
        rootView = null
        orbView = null
        titleView = null
        subtitleView = null
        pillBg = null
        windowManager = null
        isShowing = false

        if (view != null && wm != null) {
            try {
                wm.removeViewImmediate(view)
            } catch (_: Exception) {
                try {
                    wm.removeView(view)
                } catch (_: Exception) {
                }
            }
        }
    }

    /**
     * Compact 60fps glowing Arc Reactor canvas indicator inside the floating Siri pill.
     */
    private class MiniReactorView(context: Context) : View(context) {
        private var angle = 0f
        private var energy = 0f
        private var accentColor = Color.rgb(56, 232, 255)

        private val glowPaint = Paint(Paint.ANTI_ALIAS_FLAG)
        private val ringPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE
            strokeCap = Paint.Cap.ROUND
        }
        private val corePaint = Paint(Paint.ANTI_ALIAS_FLAG)
        private val arcRect = RectF()
        private var animator: ValueAnimator? = null

        fun startSpin() {
            stopSpin()
            animator = ValueAnimator.ofFloat(0f, 360f).apply {
                duration = 2600L
                repeatCount = ValueAnimator.INFINITE
                interpolator = LinearInterpolator()
                addUpdateListener {
                    angle = it.animatedValue as Float
                    energy *= 0.88f
                    invalidate()
                }
                start()
            }
        }

        fun stopSpin() {
            animator?.cancel()
            animator = null
        }

        fun setAccentColor(color: Int) {
            accentColor = color
            invalidate()
        }

        fun setLevels(mic: Float, speaker: Float) {
            val target = max(mic, speaker).coerceIn(0f, 1f)
            energy = max(energy * 0.7f, target)
            invalidate()
        }

        override fun onDraw(canvas: Canvas) {
            super.onDraw(canvas)
            val cx = width / 2f
            val cy = height / 2f
            val baseR = minOf(width, height) * 0.34f
            val pulseR = baseR * (1f + energy * 0.32f)

            val r = Color.red(accentColor)
            val g = Color.green(accentColor)
            val b = Color.blue(accentColor)

            // Outer glowing aura
            glowPaint.shader = RadialGradient(
                cx, cy, pulseR * 1.45f,
                intArrayOf(Color.argb(130, r, g, b), Color.TRANSPARENT),
                null,
                Shader.TileMode.CLAMP
            )
            canvas.drawCircle(cx, cy, pulseR * 1.45f, glowPaint)

            // Rotating outer segments
            val outerR = baseR * 1.08f
            ringPaint.color = accentColor
            ringPaint.strokeWidth = width * 0.065f
            arcRect.set(cx - outerR, cy - outerR, cx + outerR, cy + outerR)
            for (i in 0 until 4) {
                canvas.drawArc(arcRect, angle + i * 90f, 52f, false, ringPaint)
            }

            // Plasma core
            val coreR = baseR * (0.48f + energy * 0.22f)
            corePaint.shader = RadialGradient(
                cx, cy, coreR,
                intArrayOf(Color.WHITE, accentColor, Color.argb(40, r, g, b)),
                null,
                Shader.TileMode.CLAMP
            )
            canvas.drawCircle(cx, cy, coreR, corePaint)
        }
    }
}
