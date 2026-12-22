// SPDX-License-Identifier: AGPL-3.0-or-later
package io.github.gabriewg.poltergeist

/**
 * Regras puras do PiP (Fase 2): proporcao aceita pelo Android, quando o PiP
 * pode ser aberto (nunca no modo so' touchpad) e qual aviso compacto mostrar
 * dentro da janelinha (reconexao ou pedido de UAC).
 */
object PipRules {
    // Limites de proporcao aceitos pela plataforma (PictureInPictureParams).
    const val MIN_ASPECT = 0.418
    const val MAX_ASPECT = 2.39
    const val DEFAULT_W = 16
    const val DEFAULT_H = 9

    enum class Overlay { NONE, RECONNECTING, UAC }

    private fun gcd(a: Long, b: Long): Long {
        var x = a
        var y = b
        while (y != 0L) {
            val t = x % y
            x = y
            y = t
        }
        return x
    }

    /**
     * Reduz a proporcao largura:altura e prende ao intervalo aceito pelo PiP.
     * Dimensao invalida cai em 16:9; proporcoes extremas viram 1:2 ou 21:9.
     */
    fun aspectRatio(width: Int, height: Int): Pair<Int, Int> {
        if (width <= 0 || height <= 0) return DEFAULT_W to DEFAULT_H
        val w = width.toLong()
        val h = height.toLong()
        val ratio = w.toDouble() / h.toDouble()
        if (ratio < MIN_ASPECT) return 1 to 2
        if (ratio > MAX_ASPECT) return 21 to 9
        val g = gcd(w, h)
        return (w / g).toInt() to (h / g).toInt()
    }

    /** PiP so' existe com sessao ativa, video normal e suporte do aparelho. */
    fun canEnter(
        connected: Boolean,
        touchpadOnly: Boolean,
        pipSupported: Boolean,
        inPip: Boolean
    ): Boolean = connected && !touchpadOnly && pipSupported && !inPip

    /** Android 12+ entra sozinho ao apertar Home; antes disso, onUserLeaveHint. */
    fun autoEnterEnabled(
        connected: Boolean,
        touchpadOnly: Boolean,
        pipSupported: Boolean,
        inPip: Boolean
    ): Boolean = canEnter(connected, touchpadOnly, pipSupported, inPip)

    fun useUserLeaveHintFallback(sdkInt: Int): Boolean = sdkInt < 31

    /** UAC tem prioridade sobre "reconectando" no aviso da janelinha. */
    fun overlay(inPip: Boolean, reconnecting: Boolean, uacPending: Boolean): Overlay = when {
        !inPip -> Overlay.NONE
        uacPending -> Overlay.UAC
        reconnecting -> Overlay.RECONNECTING
        else -> Overlay.NONE
    }
}
