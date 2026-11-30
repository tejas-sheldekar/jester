package io.github.tupesanket1999.jester

import io.github.tupesanket1999.jester.logic.ActionChip
import io.github.tupesanket1999.jester.logic.SpeechLang
import org.junit.Assert.assertEquals
import org.junit.Test
import java.time.LocalDate

class SpeechTest {
    private val today = LocalDate.of(2026, 11, 18)

    @Test fun languagesCycleAndUnknownFallsBack() {
        assertEquals("en-IN", SpeechLang.next(""))
        assertEquals("hi-IN", SpeechLang.next("en-IN"))
        assertEquals("", SpeechLang.next("mr-IN"))
        assertEquals("en-IN", SpeechLang.next("xx-XX"))
        assertEquals("Phone default", SpeechLang.label("xx-XX"))
        assertEquals("Hindi / Hinglish", SpeechLang.label("hi-IN"))
    }

    @Test fun chipShowsTheTimeThatWasUnderstood() {
        assertEquals("Added: gym jaana · Tomorrow 08:00", ActionChip.label("added", "gym jaana", "2026-11-19 08:00", today))
        assertEquals("Moved: call mom · Today 19:00", ActionChip.label("updated", "call mom", "2026-11-18 19:00", today))
        assertEquals("Added: buy milk", ActionChip.label("added", "buy milk", null, today))
        assertEquals("Added: rent · Saturday 10:00", ActionChip.label("added", "rent", "2026-11-21 10:00", today))
        assertEquals("Added: trip · 5 Jan 2027 09:00", ActionChip.label("added", "trip", "2027-01-05 09:00", today))
        assertEquals("Done: tea", ActionChip.label("done", "tea", null, today))
        assertEquals("weird", ActionChip.label("weird", null, null, today))
    }
}
