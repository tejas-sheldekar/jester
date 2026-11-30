package io.github.tupesanket1999.jester.logic

import java.time.LocalDate
import java.time.temporal.ChronoUnit

/** Which language the speech recognizer listens for. "" = the phone's own setting. Pure data, no Android types. */
object SpeechLang {
    /** BCP-47 tag to label. Hindi is the one to pick for Hinglish: it keeps English words inside Hindi sentences. */
    val OPTIONS = listOf("" to "Phone default", "en-IN" to "English (India)", "hi-IN" to "Hindi / Hinglish", "mr-IN" to "Marathi")
    fun label(tag: String): String = OPTIONS.firstOrNull { it.first == tag }?.second ?: OPTIONS[0].second
    fun next(tag: String): String = OPTIONS[(OPTIONS.indexOfFirst { it.first == tag }.coerceAtLeast(0) + 1) % OPTIONS.size].first
}

/** Text for the chip under a chat reply: what Jester did, with the time it understood so a wrong time is obvious. */
object ActionChip {
    fun due(due: String, today: LocalDate): String {
        val d = runCatching { LocalDate.parse(due.take(10)) }.getOrNull() ?: return due
        val day = when (val days = ChronoUnit.DAYS.between(today, d)) {
            0L -> "Today"; 1L -> "Tomorrow"
            in 2L..6L -> d.dayOfWeek.name.lowercase().replaceFirstChar { it.uppercase() }
            else -> "${d.dayOfMonth} ${d.month.name.take(3).lowercase().replaceFirstChar { it.uppercase() }}" + if (days < 0 || d.year != today.year) " ${d.year}" else ""
        }
        return (day + " " + due.drop(11)).trim()
    }

    fun label(kind: String, title: String?, due: String?, today: LocalDate): String {
        val t = title ?: ""
        val at = due?.let { " · " + due(it, today) } ?: ""
        return when (kind) {
            "added" -> "Added: $t$at"
            "updated" -> "Moved: $t$at"
            "done" -> "Done: $t"
            "remembered" -> "Remembered"
            "forgot" -> "Forgot: $t"
            else -> kind
        }
    }
}
