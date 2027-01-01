package com.jarvis.assistant.control

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.graphics.Bitmap
import android.graphics.Path
import android.graphics.Rect
import android.os.Build
import android.os.Bundle
import android.util.Base64
import android.view.Display
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.util.concurrent.Executors

/**
 * Official Android AccessibilityService giving J.A.R.V.I.S. full screen awareness and
 * gesture/text/button control across any Android app without requiring root.
 */
class JarvisAccessibilityService : AccessibilityService() {

    private val screenshotExecutor = Executors.newSingleThreadExecutor()

    override fun onServiceConnected() {
        super.onServiceConnected()
        instance = this
        _isConnected.value = true
    }

    override fun onAccessibilityEvent(event: AccessibilityEvent?) {
        // On-demand queries read rootInActiveWindow directly to minimize CPU & battery overhead
    }

    override fun onInterrupt() {
        // No-op
    }

    override fun onUnbind(intent: android.content.Intent?): Boolean {
        if (instance === this) {
            instance = null
            _isConnected.value = false
        }
        return super.onUnbind(intent)
    }

    override fun onDestroy() {
        if (instance === this) {
            instance = null
            _isConnected.value = false
        }
        screenshotExecutor.shutdown()
        super.onDestroy()
    }

    private fun screenSize(): Pair<Int, Int> {
        val dm = resources.displayMetrics
        return Pair(dm.widthPixels.coerceAtLeast(1), dm.heightPixels.coerceAtLeast(1))
    }

    private fun normToPx(xNorm: Double, yNorm: Double): Pair<Float, Float> {
        val (w, h) = screenSize()
        val cx = xNorm.coerceIn(0.0, 1000.0)
        val cy = yNorm.coerceIn(0.0, 1000.0)
        return Pair(((cx / 1000.0) * (w - 1)).toFloat(), ((cy / 1000.0) * (h - 1)).toFloat())
    }

    fun getScreenUiTree(maxNodes: Int = 90): JSONObject {
        val root = rootInActiveWindow
            ?: return JSONObject().put("ok", false).put("error", "No active window available.")
        val (sw, sh) = screenSize()
        val elements = JSONArray()

        fun traverse(node: AccessibilityNodeInfo?, depth: Int) {
            if (node == null || elements.length() >= maxNodes || depth > 18) return
            val text = node.text?.toString()?.trim().orEmpty()
            val desc = node.contentDescription?.toString()?.trim().orEmpty()
            val clickable = node.isClickable
            val editable = node.isEditable
            val scrollable = node.isScrollable

            if (text.isNotEmpty() || desc.isNotEmpty() || clickable || editable) {
                val bounds = Rect()
                node.getBoundsInScreen(bounds)
                if (bounds.width() > 2 && bounds.height() > 2) {
                    val cx = ((bounds.centerX().toDouble() / sw) * 1000.0).toInt().coerceIn(0, 1000)
                    val cy = ((bounds.centerY().toDouble() / sh) * 1000.0).toInt().coerceIn(0, 1000)
                    val item = JSONObject()
                        .put("cx", cx)
                        .put("cy", cy)
                    if (text.isNotEmpty()) item.put("text", text.take(80))
                    if (desc.isNotEmpty()) item.put("desc", desc.take(80))
                    if (clickable) item.put("clickable", true)
                    if (editable) item.put("editable", true)
                    if (scrollable) item.put("scrollable", true)
                    elements.put(item)
                }
            }
            for (i in 0 until node.childCount) {
                traverse(node.getChild(i), depth + 1)
            }
        }

        traverse(root, 0)
        return JSONObject()
            .put("ok", true)
            .put("package", root.packageName?.toString().orEmpty())
            .put("screen_width", sw)
            .put("screen_height", sh)
            .put("elements", elements)
    }

    suspend fun tap(xNorm: Double, yNorm: Double, durationMs: Long = 60L): JSONObject {
        val (px, py) = normToPx(xNorm, yNorm)
        val path = Path().apply { moveTo(px, py) }
        val stroke = GestureDescription.StrokeDescription(path, 0L, durationMs.coerceIn(30L, 1500L))
        val gesture = GestureDescription.Builder().addStroke(stroke).build()
        val done = CompletableDeferred<Boolean>()
        val started = dispatchGesture(
            gesture,
            object : GestureResultCallback() {
                override fun onCompleted(gestureDescription: GestureDescription?) {
                    done.complete(true)
                }

                override fun onCancelled(gestureDescription: GestureDescription?) {
                    done.complete(false)
                }
            },
            null
        )
        if (!started) {
            return JSONObject().put("ok", false).put("error", "dispatchGesture rejected.")
        }
        val ok = withTimeoutOrNull(3000L) { done.await() } ?: false
        return JSONObject()
            .put("ok", ok)
            .put("pixel_x", px.toInt())
            .put("pixel_y", py.toInt())
    }

    suspend fun swipe(
        x1Norm: Double,
        y1Norm: Double,
        x2Norm: Double,
        y2Norm: Double,
        durationMs: Long = 350L
    ): JSONObject {
        val (px1, py1) = normToPx(x1Norm, y1Norm)
        val (px2, py2) = normToPx(x2Norm, y2Norm)
        val path = Path().apply {
            moveTo(px1, py1)
            lineTo(px2, py2)
        }
        val stroke = GestureDescription.StrokeDescription(path, 0L, durationMs.coerceIn(80L, 2000L))
        val gesture = GestureDescription.Builder().addStroke(stroke).build()
        val done = CompletableDeferred<Boolean>()
        val started = dispatchGesture(
            gesture,
            object : GestureResultCallback() {
                override fun onCompleted(gestureDescription: GestureDescription?) {
                    done.complete(true)
                }

                override fun onCancelled(gestureDescription: GestureDescription?) {
                    done.complete(false)
                }
            },
            null
        )
        if (!started) {
            return JSONObject().put("ok", false).put("error", "Swipe gesture rejected.")
        }
        val ok = withTimeoutOrNull(3500L) { done.await() } ?: false
        return JSONObject().put("ok", ok)
    }

    suspend fun clickByText(query: String): JSONObject {
        val root = rootInActiveWindow
            ?: return JSONObject().put("ok", false).put("error", "No active window.")
        val q = query.trim().lowercase()
        val (sw, sh) = screenSize()

        fun findNode(node: AccessibilityNodeInfo?): AccessibilityNodeInfo? {
            if (node == null) return null
            val text = node.text?.toString()?.lowercase().orEmpty()
            val desc = node.contentDescription?.toString()?.lowercase().orEmpty()
            if (text.contains(q) || desc.contains(q)) return node
            for (i in 0 until node.childCount) {
                val found = findNode(node.getChild(i))
                if (found != null) return found
            }
            return null
        }

        val target = findNode(root)
            ?: return JSONObject().put("ok", false).put("error", "Element '$query' not found on screen.")

        // Try direct ACTION_CLICK on node or clickable parent first
        var current: AccessibilityNodeInfo? = target
        while (current != null) {
            if (current.isClickable && current.performAction(AccessibilityNodeInfo.ACTION_CLICK)) {
                return JSONObject().put("ok", true).put("clicked", query)
            }
            current = current.parent
        }

        // Fallback to tapping the bounding box center
        val rect = Rect()
        target.getBoundsInScreen(rect)
        val cx = (rect.centerX().toDouble() / sw) * 1000.0
        val cy = (rect.centerY().toDouble() / sh) * 1000.0
        return tap(cx, cy)
    }

    fun typeText(text: String, clearFirst: Boolean = false): JSONObject {
        val root = rootInActiveWindow
            ?: return JSONObject().put("ok", false).put("error", "No active window.")

        var target = root.findFocus(AccessibilityNodeInfo.FOCUS_INPUT)
        if (target == null || !target.isEditable) {
            target = findFirstEditable(root)
        }
        if (target == null) {
            return JSONObject().put("ok", false).put("error", "No editable text field focused on screen.")
        }

        target.performAction(AccessibilityNodeInfo.ACTION_FOCUS)
        val existing = if (clearFirst) "" else target.text?.toString().orEmpty()
        val finalText = if (clearFirst || existing.isEmpty()) text else "$existing$text"

        val args = Bundle().apply {
            putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, finalText)
        }
        val ok = target.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, args)
        return JSONObject().put("ok", ok).put("typed", text)
    }

    private fun findFirstEditable(node: AccessibilityNodeInfo?): AccessibilityNodeInfo? {
        if (node == null) return null
        if (node.isEditable && node.isVisibleToUser) return node
        for (i in 0 until node.childCount) {
            val found = findFirstEditable(node.getChild(i))
            if (found != null) return found
        }
        return null
    }

    fun runGlobalAction(action: String): JSONObject {
        val code = when (action.uppercase()) {
            "HOME" -> GLOBAL_ACTION_HOME
            "BACK" -> GLOBAL_ACTION_BACK
            "RECENTS" -> GLOBAL_ACTION_RECENTS
            "NOTIFICATIONS" -> GLOBAL_ACTION_NOTIFICATIONS
            "QUICK_SETTINGS" -> GLOBAL_ACTION_QUICK_SETTINGS
            "LOCK_SCREEN" -> if (Build.VERSION.SDK_INT >= 28) GLOBAL_ACTION_LOCK_SCREEN else -1
            "TAKE_SCREENSHOT" -> if (Build.VERSION.SDK_INT >= 28) GLOBAL_ACTION_TAKE_SCREENSHOT else -1
            else -> -1
        }
        if (code == -1) {
            return JSONObject().put("ok", false).put("error", "Unsupported global action: $action")
        }
        val ok = performGlobalAction(code)
        return JSONObject().put("ok", ok).put("action", action.uppercase())
    }

    @Volatile
    private var lastFrameHash: String = ""

    @Volatile
    private var lastFramePkg: String = ""

    @Volatile
    private var lastFrameTsMs: Long = 0L

    private fun computeThumbnailHash(bmp: Bitmap): String {
        val thumb = Bitmap.createScaledBitmap(bmp, 96, 54, false)
        val pixels = IntArray(96 * 54)
        thumb.getPixels(pixels, 0, 96, 0, 0, 96, 54)
        thumb.recycle()
        val digest = java.security.MessageDigest.getInstance("SHA-256")
        val buf = ByteArray(pixels.size * 2)
        for (i in pixels.indices) {
            val p = pixels[i]
            // Quantize slightly so minor compression noise doesn't break dedup
            buf[i * 2] = (((p shr 16) and 0xF0) or (((p shr 8) and 0xF0) shr 4)).toByte()
            buf[i * 2 + 1] = (p and 0xF0).toByte()
        }
        return Base64.encodeToString(digest.digest(buf), Base64.NO_WRAP)
    }

    private fun drawNormRulers(src: Bitmap): Bitmap {
        val out = src.copy(Bitmap.Config.ARGB_8888, true)
        val canvas = android.graphics.Canvas(out)
        val w = out.width.toFloat()
        val h = out.height.toFloat()

        val barH = (h * 0.024f).coerceAtLeast(20f)
        val barW = (w * 0.055f).coerceAtLeast(30f)

        val bgPaint = android.graphics.Paint().apply {
            color = android.graphics.Color.argb(180, 6, 12, 24)
            style = android.graphics.Paint.Style.FILL
        }
        val gridPaint = android.graphics.Paint().apply {
            color = android.graphics.Color.argb(46, 56, 232, 255)
            strokeWidth = 1f
        }
        val tickPaint = android.graphics.Paint().apply {
            color = android.graphics.Color.argb(230, 56, 232, 255)
            strokeWidth = 1.5f
        }
        val textPaint = android.graphics.Paint(android.graphics.Paint.ANTI_ALIAS_FLAG).apply {
            color = android.graphics.Color.argb(245, 225, 248, 255)
            textSize = (barH * 0.62f).coerceIn(11f, 18f)
            typeface = android.graphics.Typeface.MONOSPACE
        }

        canvas.drawRect(0f, 0f, w, barH, bgPaint)
        canvas.drawRect(0f, 0f, barW, h, bgPaint)

        for (v in 100..900 step 100) {
            val px = (v / 1000f) * (w - 1f)
            val py = (v / 1000f) * (h - 1f)

            canvas.drawLine(px, barH, px, h, gridPaint)
            canvas.drawLine(barW, py, w, py, gridPaint)

            canvas.drawLine(px, 0f, px, barH, tickPaint)
            canvas.drawText(v.toString(), px + 3f, barH - 4f, textPaint)

            canvas.drawLine(0f, py, barW, py, tickPaint)
            canvas.drawText(v.toString(), 2f, py + textPaint.textSize, textPaint)
        }
        return out
    }

    suspend fun captureScreenBase64(
        maxWidth: Int = 720,
        quality: Int = 65,
        drawRulers: Boolean = true,
        forceFull: Boolean = false,
    ): JSONObject {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R) {
            return JSONObject()
                .put("ok", false)
                .put("error", "Accessibility screenshot requires Android 11+ (use get_screen_ui_tree instead).")
        }
        val activePkg = rootInActiveWindow?.packageName?.toString().orEmpty()
        val deferred = CompletableDeferred<JSONObject>()
        takeScreenshot(
            Display.DEFAULT_DISPLAY,
            screenshotExecutor,
            object : TakeScreenshotCallback {
                override fun onSuccess(screenshot: ScreenshotResult) {
                    try {
                        val hwBitmap = Bitmap.wrapHardwareBuffer(
                            screenshot.hardwareBuffer,
                            screenshot.colorSpace
                        )
                        screenshot.hardwareBuffer.close()
                        if (hwBitmap == null) {
                            deferred.complete(JSONObject().put("ok", false).put("error", "Bitmap wrap failed"))
                            return
                        }
                        val swBitmap = hwBitmap.copy(Bitmap.Config.ARGB_8888, false)
                        hwBitmap.recycle()

                        val scaled = if (swBitmap.width > maxWidth) {
                            val ratio = maxWidth.toFloat() / swBitmap.width.toFloat()
                            val h = (swBitmap.height * ratio).toInt().coerceAtLeast(1)
                            Bitmap.createScaledBitmap(swBitmap, maxWidth, h, true).also {
                                swBitmap.recycle()
                            }
                        } else {
                            swBitmap
                        }

                        // Lightweight VisionGate dedup (20s heartbeat)
                        val nowMs = System.currentTimeMillis()
                        val frameHash = computeThumbnailHash(scaled)
                        val unchanged = !forceFull &&
                            frameHash == lastFrameHash &&
                            activePkg == lastFramePkg &&
                            (nowMs - lastFrameTsMs) < 20_000L

                        if (unchanged) {
                            val w = scaled.width
                            val h = scaled.height
                            scaled.recycle()
                            deferred.complete(
                                JSONObject()
                                    .put("ok", true)
                                    .put("decision", "skip")
                                    .put("width", w)
                                    .put("height", h)
                                    .put("package", activePkg)
                                    .put("note", "VISION_GATE: UNCHANGED (reuse prior Android screen frame in memory).")
                            )
                            return
                        }

                        lastFrameHash = frameHash
                        lastFramePkg = activePkg
                        lastFrameTsMs = nowMs

                        val finalBmp = if (drawRulers) {
                            drawNormRulers(scaled).also { scaled.recycle() }
                        } else {
                            scaled
                        }

                        val baos = ByteArrayOutputStream()
                        finalBmp.compress(Bitmap.CompressFormat.JPEG, quality, baos)
                        val w = finalBmp.width
                        val h = finalBmp.height
                        finalBmp.recycle()

                        val b64 = Base64.encodeToString(baos.toByteArray(), Base64.NO_WRAP)
                        deferred.complete(
                            JSONObject()
                                .put("ok", true)
                                .put("decision", "full")
                                .put("width", w)
                                .put("height", h)
                                .put("package", activePkg)
                                .put("rulers", drawRulers)
                                .put("jpeg_b64", b64)
                        )
                    } catch (e: Exception) {
                        deferred.complete(JSONObject().put("ok", false).put("error", e.message ?: "Screenshot error"))
                    }
                }

                override fun onFailure(errorCode: Int) {
                    deferred.complete(
                        JSONObject().put("ok", false).put("error", "takeScreenshot error code: $errorCode")
                    )
                }
            }
        )
        return withTimeoutOrNull(4000L) { deferred.await() }
            ?: JSONObject().put("ok", false).put("error", "Screenshot timed out.")
    }

    companion object {
        @Volatile
        var instance: JarvisAccessibilityService? = null
            private set

        private val _isConnected = MutableStateFlow(false)
        val isConnected: StateFlow<Boolean> = _isConnected
    }
}
