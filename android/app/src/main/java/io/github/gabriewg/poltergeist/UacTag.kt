// SPDX-License-Identifier: AGPL-3.0-or-later
package io.github.gabriewg.poltergeist

import java.security.MessageDigest

/**
 * Tag de 64 bits que amarra um quadro da tela segura ao pedido de UAC atual.
 *
 * Mesmo calculo do servidor (`protocol.uac_frame_tag`): primeiros 8 bytes do
 * SHA-256 de "poltergeist-uac-frame|" + token, big-endian. `0` e' reservado
 * para "sem tag"; `1` evita colisao com esse valor.
 */
object UacTag {
    fun frameTag(token: String): Long {
        if (token.isEmpty()) return 0L
        val digest = MessageDigest.getInstance("SHA-256")
            .digest(("poltergeist-uac-frame|" + token).toByteArray(Charsets.UTF_8))
        var tag = 0L
        for (i in 0 until 8) {
            tag = (tag shl 8) or (digest[i].toLong() and 0xFFL)
        }
        return if (tag == 0L) 1L else tag
    }
}

/**
 * Portao de aprovacao do UAC: so' libera depois de um quadro seguro cujo tag
 * bate com o token do pedido atual. Trocar o token (novo pedido) descarta o
 * quadro anterior; um quadro velho nunca libera o pedido novo.
 */
class UacFrameGate {
    var currentToken: String = ""
        private set
    private var seenTag: Long = 0L

    /** Troca o token atual; retorna true se mudou (e o quadro visto foi zerado). */
    fun setToken(newToken: String): Boolean {
        if (newToken == currentToken) return false
        currentToken = newToken
        seenTag = 0L
        return true
    }

    fun clear() {
        currentToken = ""
        seenTag = 0L
    }

    /** Esquece o quadro visto sem trocar o token (ex.: app foi para segundo plano). */
    fun clearSeen() {
        seenTag = 0L
    }

    /** O tag pertence ao pedido atual? Tag 0 (sem tag/agente antigo) nunca conta. */
    fun matches(tag: Long): Boolean {
        if (currentToken.isEmpty() || tag == 0L) return false
        return tag == UacTag.frameTag(currentToken)
    }

    /** Registra um quadro seguro; so' aceita se for do pedido atual. */
    fun accept(tag: Long): Boolean {
        if (!matches(tag)) return false
        seenTag = tag
        return true
    }

    fun hasSeenCurrent(): Boolean =
        currentToken.isNotEmpty() && seenTag != 0L && seenTag == UacTag.frameTag(currentToken)
}
