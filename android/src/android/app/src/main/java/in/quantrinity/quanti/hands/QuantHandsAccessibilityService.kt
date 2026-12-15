/*
 * Copyright 2026 Quantrinity
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *     http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 *
 * QuantHandsAccessibilityService — clean-room Android "Hands" bridge.
 * No GPL / AGPL code, no proot, no OpenMinis. Every command is fail-closed and
 * bounded by an explicit package allowlist. Password / OTP / PIN / CAPTCHA /
 * CVV fields are never read or transmitted: they blank the text, flag the node
 * sensitive, and pause the agent in HANDOFF_WAITING_USER until the user resumes.
 */

package `in`.quantrinity.quanti.hands

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.content.Context
import android.content.Intent
import android.graphics.Path
import android.graphics.Rect
import android.os.Bundle
import android.provider.Settings
import android.util.Log
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.atomic.AtomicBoolean

data class HandsOutcome(val ok: Boolean, val message: String) {
    fun toJson(): JSONObject = JSONObject().put("ok", ok).put("message", message)
}

class QuantHandsAccessibilityService : AccessibilityService() {

    companion object {
        private const val TAG = "QuantHands"
        const val PREFS_NAME = "quant_hands_prefs"
        const val KEY_ALLOWED_PACKAGES = "quant_hands_allowed_packages"
        const val STATUS_HANDOFF = "HANDOFF_WAITING_USER"
        const val MAX_TREE_NODES = 400
        const val MAX_TREE_DEPTH = 40

        private val SENSITIVE_PATTERN = Regex(
            "password|passcode|otp|verification code|one[- ]time code|captcha|cvv|card security code|\\bpin\\b",
            RegexOption.IGNORE_CASE,
        )

        /** Opens the system Accessibility settings so the user can grant consent. */
        fun openSettings(context: Context) {
            val intent = Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            context.startActivity(intent)
        }
    }

    @Volatile
    private var allowedPackages: Set<String> = emptySet()

    @Volatile
    private var foregroundPackage: String = ""

    @Volatile
    private var handoffLabel: String = ""

    private val handoffPaused = AtomicBoolean(false)

    /** Host callback so the companion app can surface a resume card. */
    var handoffListener: ((String) -> Unit)? = null

    // -- Lifecycle ------------------------------------------------------------

    override fun onServiceConnected() {
        super.onServiceConnected()
        val stored = getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .getStringSet(KEY_ALLOWED_PACKAGES, emptySet()) ?: emptySet()
        allowedPackages = stored.map { it.trim() }.filter { it.isNotEmpty() }.toSet()
        Log.i(TAG, "Connected with ${allowedPackages.size} allowed package(s).")
    }

    override fun onAccessibilityEvent(event: AccessibilityEvent?) {
        val pkg = event?.packageName?.toString()
        if (!pkg.isNullOrBlank()) foregroundPackage = pkg
    }

    override fun onInterrupt() {
        Log.w(TAG, "Accessibility service interrupted by the system.")
    }

    override fun onDestroy() {
        handoffListener = null
        Log.i(TAG, "Quant Hands service destroyed.")
        super.onDestroy()
    }

    // -- Allowlist & consent --------------------------------------------------

    /** Persists the explicit package allowlist. An empty set refuses everything. */
    fun configureAllowedPackages(packages: Set<String>) {
        val normalized = packages.map { it.trim() }.filter { it.isNotEmpty() }.toSet()
        allowedPackages = normalized
        getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .edit()
            .putStringSet(KEY_ALLOWED_PACKAGES, normalized)
            .apply()
        Log.i(TAG, "Allowlist updated: ${normalized.size} package(s).")
    }

    fun allowedPackageNames(): Set<String> = allowedPackages.toSet()

    private fun isPackageAllowed(pkg: String?): Boolean =
        !pkg.isNullOrBlank() && allowedPackages.contains(pkg)

    private fun currentPackage(): String {
        val fromRoot = try {
            rootInActiveWindow?.packageName?.toString()
        } catch (_: Exception) {
            null
        }
        return if (!fromRoot.isNullOrBlank()) fromRoot else foregroundPackage
    }

    private fun ensureCanAct(action: String): HandsOutcome? {
        if (handoffPaused.get()) return HandsOutcome(false, STATUS_HANDOFF)
        if (allowedPackages.isEmpty()) {
            return HandsOutcome(false, "REFUSED: no Android Hands allowlist configured")
        }
        val pkg = currentPackage()
        if (!isPackageAllowed(pkg)) {
            return HandsOutcome(
                false,
                "REFUSED: foreground package '$pkg' is outside the Hands allowlist for $action",
            )
        }
        return null
    }

    // -- Gestures -------------------------------------------------------------

    private fun buildStroke(path: Path, durationMs: Long): GestureDescription.StrokeDescription =
        GestureDescription.StrokeDescription(path, 0L, durationMs.coerceAtLeast(1L))

    private fun dispatchInternal(stroke: GestureDescription.StrokeDescription, label: String): Boolean {
        val gesture = GestureDescription.Builder().addStroke(stroke).build()
        val accepted = dispatchGesture(
            gesture,
            object : AccessibilityService.GestureResultCallback() {
                override fun onCompleted(gestureDescription: GestureDescription?) {
                    Log.d(TAG, "$label completed")
                }

                override fun onCancelled(gestureDescription: GestureDescription?) {
                    Log.w(TAG, "$label cancelled by the system")
                }
            },
            null,
        )
        if (!accepted) Log.w(TAG, "$label rejected by the system")
        return accepted
    }

    fun dispatchTap(x: Float, y: Float): Boolean {
        if (ensureCanAct("tap") != null) return false
        val path = Path().apply {
            moveTo(x, y)
            lineTo(x, y)
        }
        return dispatchInternal(buildStroke(path, 60L), "tap")
    }

    fun dispatchLongPress(x: Float, y: Float, durationMs: Long = 600L): Boolean {
        if (ensureCanAct("long_press") != null) return false
        val path = Path().apply {
            moveTo(x, y)
            lineTo(x, y)
        }
        return dispatchInternal(buildStroke(path, durationMs.coerceIn(200L, 5_000L)), "long_press")
    }

    fun dispatchSwipe(x1: Float, y1: Float, x2: Float, y2: Float, durationMs: Long = 300L): Boolean {
        if (ensureCanAct("swipe") != null) return false
        val path = Path().apply {
            moveTo(x1, y1)
            lineTo(x2, y2)
        }
        return dispatchInternal(buildStroke(path, durationMs.coerceIn(50L, 5_000L)), "swipe")
    }

    fun performBack(): Boolean {
        if (ensureCanAct("back") != null) return false
        return performGlobalAction(GLOBAL_ACTION_BACK)
    }

    fun performHome(): Boolean {
        if (ensureCanAct("home") != null) return false
        return performGlobalAction(GLOBAL_ACTION_HOME)
    }

    fun performRecents(): Boolean {
        if (ensureCanAct("recents") != null) return false
        return performGlobalAction(GLOBAL_ACTION_RECENTS)
    }

    @Suppress("DEPRECATION")
    fun typeIntoFocusedNode(text: String): Boolean {
        if (ensureCanAct("type") != null) return false
        val root = rootInActiveWindow ?: return false
        val focused = root.findFocus(AccessibilityNodeInfo.FOCUS_INPUT) ?: return false
        try {
            if (focused.isPassword || isSensitiveNode(focused)) {
                enterHandoff("password field")
                return false
            }
            if (!focused.isEditable) return false
            val arguments = Bundle().apply {
                putCharSequence(
                    AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE,
                    text,
                )
            }
            return focused.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, arguments)
        } finally {
            if (focused !== root) focused.recycle()
        }
    }

    fun dispatchOpenApp(packageName: String): Boolean {
        if (!isPackageAllowed(packageName)) return false
        val launchIntent = packageManager.getLaunchIntentForPackage(packageName) ?: return false
        launchIntent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        startActivity(launchIntent)
        return true
    }

    // -- Accessibility tree with privacy guard --------------------------------

    private data class NodeLabel(val text: String?, val contentDesc: String?, val viewId: String?)

    private fun describeNode(node: AccessibilityNodeInfo): NodeLabel {
        val rawText = node.text?.toString()?.trim().orEmpty()
        val rawDesc = node.contentDescription?.toString()?.trim().orEmpty()
        return NodeLabel(
            text = rawText.ifEmpty { null },
            contentDesc = rawDesc.ifEmpty { null },
            viewId = node.viewIdResourceName,
        )
    }

    private fun matchesSensitive(value: String?): Boolean {
        val candidate = value?.trim().orEmpty()
        if (candidate.isEmpty()) return false
        return SENSITIVE_PATTERN.containsMatchIn(candidate)
    }

    /**
     * A node is sensitive when Android flags it as a password field, or when its
     * visible text, content description, or view-id (e.g. `otp_input`,
     * `pin_code`, `cvv`, `captcha`, `password`) matches the sensitive pattern.
     */
    private fun isSensitiveNode(node: AccessibilityNodeInfo): Boolean {
        if (node.isPassword) return true
        val text = node.text?.toString()
        val desc = node.contentDescription?.toString()
        val viewId = node.viewIdResourceName
        return matchesSensitive(text) || matchesSensitive(desc) || matchesSensitive(viewId)
    }

    private fun sensitiveLabelFor(
        text: String?,
        desc: String?,
        viewId: String?,
        isPassword: Boolean,
    ): String {
        if (isPassword) return "password field"
        val haystack = listOfNotNull(text, desc, viewId).joinToString(" ").trim()
        if (haystack.isEmpty()) return "sensitive field"
        val lower = haystack.lowercase()
        return when {
            lower.contains("captcha") -> "captcha challenge"
            lower.contains("otp") ||
                lower.contains("verification code") ||
                lower.contains("one-time code") ||
                lower.contains("one time code") -> "one-time code field"
            lower.contains("password") || lower.contains("passcode") -> "password field"
            lower.contains("cvv") || lower.contains("card security code") -> "card security code field"
            Regex("\\bpin\\b").containsMatchIn(lower) -> "PIN field"
            else -> "sensitive field"
        }
    }

    private fun buildNodeJson(node: AccessibilityNodeInfo, label: NodeLabel, sensitive: Boolean): JSONObject {
        val bounds = Rect().also { node.getBoundsInScreen(it) }
        return JSONObject()
            .put("id", if (sensitive) "redacted-sensitive" else label.viewId ?: "")
            .put("text", if (sensitive) "" else label.text ?: "")
            .put("contentDesc", if (sensitive) "" else label.contentDesc ?: "")
            .put("className", node.className?.toString() ?: "")
            .put(
                "bounds",
                JSONObject()
                    .put("x", bounds.left)
                    .put("y", bounds.top)
                    .put("width", bounds.width())
                    .put("height", bounds.height()),
            )
            .put("clickable", node.isClickable)
            .put("editable", node.isEditable)
            .put("isPassword", node.isPassword)
            .put("sensitive", sensitive)
    }

    /**
     * Captures the active window as JSON. Any password / OTP / PIN / CAPTCHA /
     * CVV node is redacted (text and contentDescription set to "") and triggers
     * a human hand-off pause. Secret text is never read out or transmitted.
     */
    @Suppress("DEPRECATION")
    fun captureAccessibilityTree(root: AccessibilityNodeInfo?): String {
        val nodes = JSONArray()
        var visited = 0
        var sensitiveLabel: String? = null

        fun visit(node: AccessibilityNodeInfo?, depth: Int) {
            if (node == null || depth > MAX_TREE_DEPTH || visited >= MAX_TREE_NODES) return
            visited += 1

            val label = describeNode(node)
            val sensitive = isSensitiveNode(node)
            if (sensitive && sensitiveLabel == null) {
                sensitiveLabel = sensitiveLabelFor(
                    label.text,
                    label.contentDesc,
                    label.viewId,
                    node.isPassword,
                )
            }
            nodes.put(buildNodeJson(node, label, sensitive))

            val childCount = node.childCount
            for (index in 0 until childCount) {
                val child = try {
                    node.getChild(index)
                } catch (_: Exception) {
                    null
                }
                visit(child, depth + 1)
                try {
                    child?.recycle()
                } catch (_: Exception) {
                    // Best-effort cleanup.
                }
            }
        }

        visit(root, 0)

        val label = sensitiveLabel
        if (label != null) enterHandoff(label)

        return JSONObject()
            .put("capturedAt", System.currentTimeMillis())
            .put("packageName", currentPackage())
            .put(
                "handoff",
                JSONObject()
                    .put("required", handoffPaused.get())
                    .put("label", handoffLabel),
            )
            .put("nodeCount", nodes.length())
            .put("nodes", nodes)
            .toString()
    }

    fun enterHandoff(label: String) {
        if (handoffPaused.compareAndSet(false, true)) {
            handoffLabel = label
            Log.w(TAG, "Hand-off required: $label. Agent actions paused.")
            val listener = handoffListener
            try {
                listener?.invoke(label)
            } catch (error: Exception) {
                Log.w(TAG, "hand-off listener failed", error)
            }
        } else if (handoffLabel.isEmpty()) {
            handoffLabel = label
        }
    }

    fun resumeAfterHandoff() {
        handoffPaused.set(false)
        handoffLabel = ""
        Log.i(TAG, "Hand-off resumed by the user.")
    }

    fun isHandoffPaused(): Boolean = handoffPaused.get()

    // -- Command entry point --------------------------------------------------

    fun dispatchCommand(kind: String, params: JSONObject = JSONObject()): HandsOutcome {
        if (handoffPaused.get()) return HandsOutcome(false, STATUS_HANDOFF)
        val normalized = kind.trim().lowercase()

        if (normalized == "open_app") {
            val pkg = params.optString("package", "").trim()
            if (pkg.isEmpty()) return HandsOutcome(false, "MISSING_PACKAGE")
            if (!isPackageAllowed(pkg)) {
                return HandsOutcome(false, "REFUSED: '$pkg' is outside the Hands allowlist")
            }
            val launched = dispatchOpenApp(pkg)
            return HandsOutcome(launched, if (launched) "open_app: $pkg" else "APP_NOT_FOUND: $pkg")
        }

        val blocked = ensureCanAct(normalized)
        if (blocked != null) return blocked

        return when (normalized) {
            "tap" -> {
                val ok = dispatchTap(
                    params.optDouble("x", 0.0).toFloat(),
                    params.optDouble("y", 0.0).toFloat(),
                )
                HandsOutcome(ok, if (ok) "tap dispatched" else "tap rejected")
            }
            "long_press" -> {
                val ok = dispatchLongPress(
                    params.optDouble("x", 0.0).toFloat(),
                    params.optDouble("y", 0.0).toFloat(),
                    params.optLong("durationMs", 600L),
                )
                HandsOutcome(ok, if (ok) "long_press dispatched" else "long_press rejected")
            }
            "swipe" -> {
                val ok = dispatchSwipe(
                    params.optDouble("x1", 0.0).toFloat(),
                    params.optDouble("y1", 0.0).toFloat(),
                    params.optDouble("x2", 0.0).toFloat(),
                    params.optDouble("y2", 0.0).toFloat(),
                    params.optLong("durationMs", 300L),
                )
                HandsOutcome(ok, if (ok) "swipe dispatched" else "swipe rejected")
            }
            "type" -> {
                val text = params.optString("text", "")
                if (text.isEmpty()) {
                    HandsOutcome(false, "EMPTY_TEXT")
                } else {
                    val ok = typeIntoFocusedNode(text)
                    HandsOutcome(ok, if (ok) "text entered" else "type rejected")
                }
            }
            "back" -> HandsOutcome(performBack(), "back")
            "home" -> HandsOutcome(performHome(), "home")
            "recents" -> HandsOutcome(performRecents(), "recents")
            "read_tree" -> HandsOutcome(true, captureAccessibilityTree(rootInActiveWindow))
            "screenshot" -> HandsOutcome(false, "screenshot is not available through the accessibility service")
            "shell_read", "shell_write" ->
                HandsOutcome(false, "shell commands are not available on the Android Hands service")
            else -> HandsOutcome(false, "unsupported command '$kind'")
        }
    }
}
