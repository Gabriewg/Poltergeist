// SPDX-License-Identifier: AGPL-3.0-or-later
package io.github.gabriewg.poltergeist

/**
 * Movimento pendente entre dois flushes (~8 ms).
 *
 * O movimento absoluto (modo Toque) guarda so' o ultimo ponto, que e'
 * idempotente. O relativo (touchpad) soma os deltas: descartar os eventos
 * intermediarios perdia deslocamento e fazia o cursor parecer lento/travado.
 */
class MoveQueue {
    private var absX = 0f
    private var absY = 0f
    private var hasAbs = false
    private var relX = 0f
    private var relY = 0f

    fun addAbs(nx: Float, ny: Float) {
        absX = nx
        absY = ny
        hasAbs = true
        relX = 0f
        relY = 0f
    }

    fun addRel(dx: Float, dy: Float) {
        hasAbs = false
        relX += dx
        relY += dy
    }

    fun clear() {
        hasAbs = false
        relX = 0f
        relY = 0f
    }

    /** Entrega o que estiver pendente, na ordem: absoluto e depois relativo. */
    fun drain(onAbs: (Float, Float) -> Unit, onRel: (Float, Float) -> Unit) {
        if (hasAbs) {
            hasAbs = false
            onAbs(absX, absY)
        }
        if (relX != 0f || relY != 0f) {
            val dx = relX
            val dy = relY
            relX = 0f
            relY = 0f
            onRel(dx, dy)
        }
    }
}
