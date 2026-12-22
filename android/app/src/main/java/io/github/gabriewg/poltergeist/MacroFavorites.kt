// SPDX-License-Identifier: AGPL-3.0-or-later
package io.github.gabriewg.poltergeist

/**
 * Regras puras da barra fixa de macros favoritas (Fase 2): quais macros
 * aparecem, em que ordem, quando a barra some e o que conta como toque
 * repetido. A persistencia fica no JSON `macros` (flag "f" em cada macro).
 */
object MacroFavorites {
    // Janela para ignorar o segundo toque de um toque duplo acidental.
    const val TAP_GUARD_MS = 300L

    /** Indices das favoritas na ordem da lista de macros (sem limite). */
    fun favoriteIndices(favorites: List<Boolean>): List<Int> =
        favorites.indices.filter { favorites[it] }

    /** Toque repetido dentro da janela de protecao contra toque duplo. */
    fun isDuplicateTap(
        nowMs: Long,
        lastTapMs: Long,
        windowMs: Long = TAP_GUARD_MS
    ): Boolean = lastTapMs > 0L && nowMs >= lastTapMs && nowMs - lastTapMs < windowMs

    /**
     * A barra aparece mesmo com a barra inferior oculta, mas some sem favoritas,
     * no PiP, no modo so' touchpad, com teclado aberto, com gamepad ligado e
     * durante um pedido de UAC (tela segura).
     */
    fun barVisible(
        connected: Boolean,
        inPip: Boolean,
        touchpadOnly: Boolean,
        keyboardVisible: Boolean,
        gamepadOn: Boolean,
        uacPromptActive: Boolean,
        favoriteCount: Int
    ): Boolean = connected &&
        !inPip &&
        !touchpadOnly &&
        !keyboardVisible &&
        !gamepadOn &&
        !uacPromptActive &&
        favoriteCount > 0

    /** Sem conexao ou com entrada bloqueada pelo UAC, os chips ficam apagados. */
    fun barBlocked(connected: Boolean, uacBlocked: Boolean): Boolean =
        !connected || uacBlocked
}
