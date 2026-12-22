// SPDX-License-Identifier: AGPL-3.0-or-later
package io.github.gabriewg.poltergeist

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class UacFrameGateTest {

    @Test
    fun frameTagMatchesServerVector() {
        // Mesmo vetor conferido no servidor (protocol.uac_frame_tag).
        assertEquals(0x6d2969ced08371dcL, UacTag.frameTag("a".repeat(16)))
        assertEquals(0x1f0f3fbd0590426bL, UacTag.frameTag("b".repeat(16)))
        assertEquals(0L, UacTag.frameTag(""))
        assertNotEquals(0L, UacTag.frameTag("token"))
    }

    @Test
    fun oldFrameNeverEnablesNewRequest() {
        val gate = UacFrameGate()
        val tagAntigo = UacTag.frameTag("pedido-antigo")
        val tagNovo = UacTag.frameTag("pedido-novo")

        assertTrue(gate.setToken("pedido-antigo"))
        assertFalse(gate.hasSeenCurrent())
        assertFalse(gate.accept(0L))
        assertFalse(gate.hasSeenCurrent())
        assertTrue(gate.accept(tagAntigo))
        assertTrue(gate.hasSeenCurrent())

        // Chegou um pedido novo: o quadro visto do antigo nao vale mais.
        assertTrue(gate.setToken("pedido-novo"))
        assertFalse(gate.hasSeenCurrent())
        assertFalse(gate.accept(tagAntigo))
        assertFalse(gate.hasSeenCurrent())
        assertFalse(gate.matches(tagAntigo))
        assertTrue(gate.matches(tagNovo))

        // So' um quadro do pedido novo libera.
        assertTrue(gate.accept(tagNovo))
        assertTrue(gate.hasSeenCurrent())
    }

    @Test
    fun sameTokenRefreshKeepsSeenFrameAndClearSeenBlocksAgain() {
        val gate = UacFrameGate()
        val tag = UacTag.frameTag("pedido-atual")
        gate.setToken("pedido-atual")
        assertTrue(gate.accept(tag))
        assertTrue(gate.hasSeenCurrent())

        assertFalse(gate.setToken("pedido-atual"))
        assertTrue(gate.hasSeenCurrent())

        gate.clearSeen()
        assertFalse(gate.hasSeenCurrent())
        assertTrue(gate.accept(tag))
        assertTrue(gate.hasSeenCurrent())

        gate.clear()
        assertFalse(gate.hasSeenCurrent())
        assertFalse(gate.accept(tag))
    }
}
