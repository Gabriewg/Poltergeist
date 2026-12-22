// SPDX-License-Identifier: AGPL-3.0-or-later
package io.github.gabriewg.poltergeist

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class MoveQueueTest {

    @Test
    fun relativeMovesSumInsteadOfDropping() {
        val q = MoveQueue()
        q.addRel(1.5f, -2f)
        q.addRel(0.25f, 0.5f)
        q.addRel(0.25f, 1.5f)
        var got: Pair<Float, Float>? = null
        q.drain(onAbs = { _, _ -> }, onRel = { dx, dy -> got = dx to dy })
        assertEquals(2f, got!!.first, 0.0001f)
        assertEquals(0f, got!!.second, 0.0001f)

        // Depois do flush nao sobra nada pendente.
        var called = false
        q.drain(onAbs = { _, _ -> called = true }, onRel = { _, _ -> called = true })
        assertFalse(called)
    }

    @Test
    fun absoluteKeepsLastPointAndClearsRelative() {
        val q = MoveQueue()
        q.addRel(10f, 10f)
        q.addAbs(0.2f, 0.3f)
        q.addAbs(0.7f, 0.8f)
        var abs: Pair<Float, Float>? = null
        var rel = false
        q.drain(onAbs = { x, y -> abs = x to y }, onRel = { _, _ -> rel = true })
        assertEquals(0.7f, abs!!.first, 0.0001f)
        assertEquals(0.8f, abs!!.second, 0.0001f)
        assertFalse(rel)

        q.addAbs(0.1f, 0.1f)
        q.addRel(0.5f, 0.5f)
        var absCalled = false
        var relGot: Pair<Float, Float>? = null
        q.drain(onAbs = { _, _ -> absCalled = true }, onRel = { dx, dy -> relGot = dx to dy })
        assertFalse(absCalled)
        assertEquals(0.5f, relGot!!.first, 0.0001f)
        assertEquals(0.5f, relGot!!.second, 0.0001f)

        q.addRel(1f, 1f)
        q.clear()
        var any = false
        q.drain(onAbs = { _, _ -> any = true }, onRel = { _, _ -> any = true })
        assertFalse(any)
    }

    @Test
    fun tinyRelativeStepsAccumulateUntilFlush() {
        val q = MoveQueue()
        repeat(5) { q.addRel(0.1f, -0.05f) }
        var got: Pair<Float, Float>? = null
        q.drain(onAbs = { _, _ -> }, onRel = { dx, dy -> got = dx to dy })
        assertTrue(got != null)
        assertEquals(0.5f, got!!.first, 0.0001f)
        assertEquals(-0.25f, got!!.second, 0.0001f)
    }
}
