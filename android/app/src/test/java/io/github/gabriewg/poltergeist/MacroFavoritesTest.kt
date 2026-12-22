// SPDX-License-Identifier: AGPL-3.0-or-later
package io.github.gabriewg.poltergeist

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class MacroFavoritesTest {

    @Test
    fun favoriteIndicesKeepListOrderWithoutLimit() {
        assertEquals(emptyList<Int>(), MacroFavorites.favoriteIndices(emptyList()))
        assertEquals(emptyList<Int>(), MacroFavorites.favoriteIndices(listOf(false, false)))
        assertEquals(listOf(0, 2, 3), MacroFavorites.favoriteIndices(listOf(true, false, true, true)))
        val muitas = List(40) { it % 3 == 0 }
        assertEquals((0 until 40 step 3).toList(), MacroFavorites.favoriteIndices(muitas))
    }

    @Test
    fun duplicateTapGuardUsesWindow() {
        assertFalse(MacroFavorites.isDuplicateTap(1000L, 0L))
        assertTrue(MacroFavorites.isDuplicateTap(1000L, 900L))
        assertTrue(MacroFavorites.isDuplicateTap(1299L, 1000L))
        assertFalse(MacroFavorites.isDuplicateTap(1300L, 1000L))
        assertFalse(MacroFavorites.isDuplicateTap(1000L, 1000L, windowMs = 0L))
        // Relogio andou para tras (nunca deveria acontecer): nao bloqueia.
        assertFalse(MacroFavorites.isDuplicateTap(900L, 1000L))
    }

    @Test
    fun barVisibilityMatrix() {
        fun vis(
            connected: Boolean = true,
            inPip: Boolean = false,
            touchpadOnly: Boolean = false,
            keyboardVisible: Boolean = false,
            gamepadOn: Boolean = false,
            uacPromptActive: Boolean = false,
            favoriteCount: Int = 2
        ) = MacroFavorites.barVisible(
            connected, inPip, touchpadOnly, keyboardVisible, gamepadOn,
            uacPromptActive, favoriteCount
        )

        assertTrue(vis())
        assertFalse(vis(connected = false))
        assertFalse(vis(inPip = true))
        assertFalse(vis(touchpadOnly = true))
        assertFalse(vis(keyboardVisible = true))
        assertFalse(vis(gamepadOn = true))
        assertFalse(vis(uacPromptActive = true))
        assertFalse(vis(favoriteCount = 0))
    }

    @Test
    fun barBlockedWhenDisconnectedOrUacBlocked() {
        assertFalse(MacroFavorites.barBlocked(true, false))
        assertTrue(MacroFavorites.barBlocked(false, false))
        assertTrue(MacroFavorites.barBlocked(true, true))
        assertTrue(MacroFavorites.barBlocked(false, true))
    }
}
