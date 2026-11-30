package io.github.tupesanket1999.jester.logic

import kotlin.math.abs
import kotlin.math.roundToInt

/** Size of the floating character: a multiplier on its default size (1.0 = Medium). Pure logic, no Android types. */
object RobotScale {
    const val MIN = 0.6f
    const val MAX = 2.0f
    const val DEFAULT = 1.0f
    /** Slider step: changes smaller than this do not resize the window (keeps a dragged slider from thrashing layout). */
    const val STEP = 0.05f
    private const val EPS = 0.01f

    /** Chips on Me, and what Bigger / Smaller in the menu step through. */
    val PRESETS = listOf("Small" to 0.75f, "Medium" to 1.0f, "Large" to 1.4f, "Huge" to 1.8f)

    fun clamp(v: Float): Float = if (v.isNaN()) DEFAULT else v.coerceIn(MIN, MAX)

    /** Clamped and rounded to [STEP] (0.6, 0.65, ... 2.0). */
    fun snap(v: Float): Float = clamp((clamp(v) / STEP).roundToInt() * STEP)

    /** Preset name for [v] ("Large"), or "Custom" when it is not one. */
    fun label(v: Float): String = PRESETS.firstOrNull { abs(it.second - v) < EPS }?.first ?: "Custom"

    /** "140%" */
    fun percent(v: Float): String = "${(clamp(v) * 100).roundToInt()}%"

    /** Next preset above [v]; [v] itself at or past the largest (no wrap-around). */
    fun bigger(v: Float): Float = PRESETS.firstOrNull { it.second > v + EPS }?.second ?: clamp(v)

    /** Next preset below [v]; [v] itself at or below the smallest (no wrap-around). */
    fun smaller(v: Float): Float = PRESETS.lastOrNull { it.second < v - EPS }?.second ?: clamp(v)
}
