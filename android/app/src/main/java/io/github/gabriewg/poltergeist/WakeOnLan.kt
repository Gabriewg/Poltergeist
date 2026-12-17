// SPDX-License-Identifier: AGPL-3.0-or-later
package io.github.gabriewg.poltergeist

import org.json.JSONArray
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress

/**
 * Wake-on-LAN: envia o pacote magico (6x FF + 16x MAC) em broadcast nas portas
 * 9 e 7. O PC desligado nao responde ao app, entao o MAC e' guardado quando o
 * servidor anuncia `wol_macs` no SCREEN ou na descoberta UDP.
 */
object WakeOnLan {

    private val MAC_RE = Regex("^[0-9a-f]{2}(:[0-9a-f]{2}){5}$")
    private val PORTS = intArrayOf(9, 7)

    fun normalize(mac: String?): String? {
        val limpo = mac?.trim()?.lowercase()?.replace('-', ':') ?: return null
        if (!MAC_RE.matches(limpo)) return null
        if (limpo == "00:00:00:00:00:00" || limpo == "ff:ff:ff:ff:ff:ff") return null
        val primeiro = limpo.substring(0, 2).toIntOrNull(16) ?: return null
        if (primeiro and 1 != 0) return null
        return limpo
    }

    fun collect(array: JSONArray?): List<String> {
        if (array == null) return emptyList()
        val out = LinkedHashSet<String>()
        for (i in 0 until array.length()) {
            normalize(array.optString(i, ""))?.let { out.add(it) }
        }
        return out.toList()
    }

    fun parseList(text: String?): List<String> {
        if (text.isNullOrBlank()) return emptyList()
        return text.split(',', ';', ' ')
            .mapNotNull { normalize(it) }
            .distinct()
    }

    fun magicPacket(mac: String): ByteArray? {
        val normalizado = normalize(mac) ?: return null
        val endereco = ByteArray(6)
        val partes = normalizado.split(':')
        for (i in 0 until 6) {
            endereco[i] = (partes[i].toIntOrNull(16) ?: return null).toByte()
        }
        val packet = ByteArray(102)
        for (i in 0 until 6) packet[i] = 0xFF.toByte()
        for (rep in 0 until 16) {
            System.arraycopy(endereco, 0, packet, 6 + rep * 6, 6)
        }
        return packet
    }

    /** Envia para todos os MACs em todos os broadcasts; devolve quantos pacotes sairam. */
    fun send(macs: List<String>): Int {
        val packets = macs.mapNotNull { magicPacket(it) }.distinctBy { it.toList() }
        if (packets.isEmpty()) return 0
        var enviados = 0
        var socket: DatagramSocket? = null
        try {
            socket = DatagramSocket().apply {
                broadcast = true
                soTimeout = 300
            }
            val enderecos = Discovery.broadcastAddresses()
            for (packet in packets) {
                for (address: InetAddress in enderecos) {
                    for (port in PORTS) {
                        try {
                            socket.send(DatagramPacket(packet, packet.size, address, port))
                            enviados++
                        } catch (_: Exception) {
                        }
                    }
                }
            }
        } catch (_: Exception) {
        } finally {
            try {
                socket?.close()
            } catch (_: Exception) {
            }
        }
        return enviados
    }
}
