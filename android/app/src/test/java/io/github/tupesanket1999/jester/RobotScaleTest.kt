package io.github.tupesanket1999.jester

import io.github.tupesanket1999.jester.logic.RobotScale
import org.junit.Assert.assertEquals
import org.junit.Test

class RobotScaleTest {
    private val d = 1e-4f

    @Test fun clampKeepsRangeAndFallsBackOnNaN() {
        assertEquals(0.6f, RobotScale.clamp(0.1f), d)
        assertEquals(2.0f, RobotScale.clamp(5f), d)
        assertEquals(1.25f, RobotScale.clamp(1.25f), d)
        assertEquals(1.0f, RobotScale.clamp(Float.NaN), d)
    }

    @Test fun snapRoundsToStepInsideRange() {
        assertEquals(1.25f, RobotScale.snap(1.26f), d)
        assertEquals(0.75f, RobotScale.snap(0.74f), d)
        assertEquals(0.6f, RobotScale.snap(0.2f), d)
        assertEquals(2.0f, RobotScale.snap(2.4f), d)
    }

    @Test fun presetsAndLabels() {
        assertEquals(listOf(0.75f, 1.0f, 1.4f, 1.8f), RobotScale.PRESETS.map { it.second })
        assertEquals("Small", RobotScale.label(0.75f))
        assertEquals("Medium", RobotScale.label(1.0f))
        assertEquals("Large", RobotScale.label(RobotScale.snap(1.4f)))
        assertEquals("Huge", RobotScale.label(1.8f))
        assertEquals("Custom", RobotScale.label(0.9f))
        assertEquals("140%", RobotScale.percent(1.4f))
        assertEquals("60%", RobotScale.percent(0.1f))
        assertEquals("200%", RobotScale.percent(2.0f))
    }

    @Test fun biggerStepsUpThroughPresetsAndStopsAtTheTop() {
        assertEquals(0.75f, RobotScale.bigger(0.6f), d)
        assertEquals(1.0f, RobotScale.bigger(0.75f), d)
        assertEquals(1.0f, RobotScale.bigger(0.9f), d)
        assertEquals(1.8f, RobotScale.bigger(1.4f), d)
        assertEquals(1.8f, RobotScale.bigger(1.8f), d)
        assertEquals(2.0f, RobotScale.bigger(2.0f), d)
    }

    @Test fun smallerStepsDownThroughPresetsAndStopsAtTheBottom() {
        assertEquals(1.4f, RobotScale.smaller(1.8f), d)
        assertEquals(1.8f, RobotScale.smaller(2.0f), d)
        assertEquals(0.75f, RobotScale.smaller(0.9f), d)
        assertEquals(0.75f, RobotScale.smaller(0.75f), d)
        assertEquals(0.6f, RobotScale.smaller(0.6f), d)
    }
}
