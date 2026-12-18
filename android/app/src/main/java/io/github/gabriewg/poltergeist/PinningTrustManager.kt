// SPDX-License-Identifier: AGPL-3.0-or-later
package io.github.gabriewg.poltergeist

import java.security.KeyStore
import java.security.cert.CertificateException
import java.security.cert.X509Certificate
import javax.net.ssl.TrustManagerFactory
import javax.net.ssl.X509TrustManager

/** O certificado apresentado nao tem a mesma chave publica da ultima vez. */
class PinningException(val expected: String, val actual: String) :
    CertificateException("a chave publica do servidor mudou")

/**
 * Confia no certificado cuja chave publica (SPKI) confere com a impressao
 * digital salva no pareamento.
 *
 * Excecao segura: quando o `host` conectado e' um nome DNS (ex.: o nome
 * MagicDNS `<pc>.ts.net`) e o servidor apresenta um certificado de CA publica
 * valido para esse nome (Let's Encrypt via `tailscale cert`, usado pelo cliente
 * web sem aviso), a cadeia do sistema + a conferencia do hostname autenticam
 * o servidor. E' o mesmo caminho que o navegador usa. Conexoes por IP e o
 * certificado autoassinado continuam exigindo o pin salvo.
 *
 * Nao existe "confiar em tudo": quando a digital nao bate (e nao ha' um
 * certificado publico valido para o host), a conexao e' derrubada com
 * [PinningException] para a Activity mostrar o aviso de MITM.
 */
class PinningTrustManager(
    private val expected: String?,
    private val host: String? = null,
) : X509TrustManager {

    override fun checkClientTrusted(chain: Array<out X509Certificate>?, authType: String?) {
        throw CertificateException("o cliente nao autentica por certificado")
    }

    override fun checkServerTrusted(chain: Array<out X509Certificate>?, authType: String?) {
        val cert = chain?.firstOrNull() ?: throw CertificateException("servidor sem certificado")
        val actual = LocalCrypto.spkiFingerprint(cert)
        // Sem digital salva (sondagem do primeiro pareamento) qualquer
        // certificado e aceito; a Activity so conecta de verdade depois que o
        // usuario confirma a impressao digital.
        if (expected.isNullOrEmpty()) return
        if (actual == expected) return
        if (!host.isNullOrEmpty() && matchesHost(host, cert) && trustedBySystem(chain, authType)) {
            return
        }
        throw PinningException(expected, actual)
    }

    override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()

    @Suppress("UNCHECKED_CAST")
    private fun trustedBySystem(chain: Array<out X509Certificate>?, authType: String?): Boolean {
        return try {
            val factory = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm())
            factory.init(null as KeyStore?)
            val manager = factory.trustManagers
                .filterIsInstance<X509TrustManager>()
                .firstOrNull() ?: return false
            manager.checkServerTrusted(chain as Array<X509Certificate>, authType ?: "UNKNOWN")
            true
        } catch (_: Exception) {
            false
        }
    }

    /** Confere o SAN dNSName do certificado (com curinga de um rotulo). */
    private fun matchesHost(rawHost: String, cert: X509Certificate): Boolean {
        val target = rawHost.trim().lowercase().trimEnd('.')
        if (target.isEmpty()) return false
        val sans = try {
            cert.subjectAlternativeNames
        } catch (_: Exception) {
            null
        } ?: return false
        for (entry in sans) {
            if (entry.size < 2 || (entry[0] as? Int) != 2) continue
            val name = (entry[1] as? String)?.trim()?.lowercase()?.trimEnd('.') ?: continue
            if (name == target) return true
            if (name.startsWith("*.")) {
                val suffix = name.substring(1) // ".dominio"
                if (target.endsWith(suffix) &&
                    target.count { it == '.' } == suffix.count { it == '.' }
                ) {
                    return true
                }
            }
        }
        return false
    }
}
