// SPDX-License-Identifier: AGPL-3.0-or-later
package io.github.gabriewg.poltergeist

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class PipRulesTest {

    @Test
    fun aspectRatioReducesAndClamps() {
        assertEquals(16 to 9, PipRules.aspectRatio(1280, 720))
        assertEquals(16 to 9, PipRules.aspectRatio(1920, 1080))
        assertEquals(9 to 20, PipRules.aspectRatio(720, 1600))
        assertEquals(16 to 9, PipRules.aspectRatio(0, 720))
        assertEquals(16 to 9, PipRules.aspectRatio(1280, -1))
        // Proporcoes extremas ficam dentro dos limites aceitos pelo Android.
        assertEquals(1 to 2, PipRules.aspectRatio(100, 1000))
        assertEquals(21 to 9, PipRules.aspectRatio(4000, 1000))
        val (w, h) = PipRules.aspectRatio(1000, 4000)
        val r = w.toDouble() / h.toDouble()
        assertTrue(r >= PipRules.MIN_ASPECT && r <= PipRules.MAX_ASPECT)
    }

    @Test
    fun pipOnlyWithNormalSession() {
        assertTrue(PipRules.canEnter(true, false, true, false))
        assertFalse(PipRules.canEnter(false, false, true, false))
        assertFalse(PipRules.canEnter(true, true, true, false))
        assertFalse(PipRules.canEnter(true, false, false, false))
        assertFalse(PipRules.canEnter(true, false, true, true))
        assertTrue(PipRules.autoEnterEnabled(true, false, true, false))
        assertFalse(PipRules.autoEnterEnabled(true, true, true, false))
        assertFalse(PipRules.autoEnterEnabled(true, false, true, true))
    }

    @Test
    fun userLeaveHintFallbackOnlyBeforeAndroid12() {
        assertTrue(PipRules.useUserLeaveHintFallback(29))
        assertTrue(PipRules.useUserLeaveHintFallback(30))
        assertFalse(PipRules.useUserLeaveHintFallback(31))
        assertFalse(PipRules.useUserLeaveHintFallback(33))
    }

    @Test
    fun overlayOnlyInsidePipAndUacWins() {
        assertEquals(PipRules.Overlay.NONE, PipRules.overlay(false, true, true))
        assertEquals(PipRules.Overlay.NONE, PipRules.overlay(true, false, false))
        assertEquals(PipRules.Overlay.RECONNECTING, PipRules.overlay(true, true, false))
        assertEquals(PipRules.Overlay.UAC, PipRules.overlay(true, false, true))
        assertEquals(PipRules.Overlay.UAC, PipRules.overlay(true, true, true))
    }
}
