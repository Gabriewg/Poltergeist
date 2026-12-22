// SPDX-License-Identifier: AGPL-3.0-or-later
package io.github.gabriewg.poltergeist

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import org.json.JSONArray
import org.json.JSONObject
import java.io.BufferedInputStream
import java.io.BufferedOutputStream
import java.io.DataInputStream
import java.io.DataOutputStream
import java.io.IOException
import java.net.InetSocketAddress
import java.net.Socket
import java.nio.ByteBuffer
import java.security.SecureRandom
import java.security.cert.X509Certificate
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLSocket

/**
 * Cliente do servidor do PC.
 *
 * O transporte e' TLS 1.3 com pinning da chave publica (SPKI): o app so fala
 * com o PC cuja impressao digital foi confirmada no pareamento. Dentro do TLS,
 * o PIN nunca trafega — o app responde ao nonce do servidor com
 * HMAC-SHA256(PBKDF2(pin), nonce).
 *
 * No primeiro pareamento por QR, o app usa o token do QR (tambem por HMAC) e
 * recebe do servidor uma chave exclusiva do aparelho; nas conexoes seguintes
 * autentica com essa chave, sem PIN.
 *
 * Uma thread le os quadros (JPEG) e decodifica em dois bitmaps alternados,
 * outra thread envia os eventos de entrada e uma terceira mede a latencia.
 */
class RemoteClient(
    private val host: String,
    private val port: Int,
    private val pin: String?,
    private val expectedFingerprint: String?,
    var width: Int,
    var quality: Int,
    var fps: Int,
    var bitrate: Int,
    private val pairToken: String? = null,
    private val deviceId: String? = null,
    private val deviceKey: String? = null
) {

    /** Recebe o video H.264/HEVC ja no formato do protocolo (sem copia extra). */
    interface VideoSink {
        fun onVideoConfig(width: Int, height: Int, csd: ByteArray, codec: String)
        fun onVideoFrame(data: ByteArray, keyframe: Boolean)
    }

    interface Listener {
        fun onConnected()
        fun onScreenInfo(info: JSONObject)
        fun onFrame(bitmap: Bitmap, cursorNx: Float, cursorNy: Float)

        /**
         * Quadro JPEG da tela segura do UAC (MSG_VIDEO_SECURE, 0x29), com o tag
         * de 64 bits do pedido atual. Servidor antigo nao manda esse tipo; o
         * app so' libera "Aprovar" quando o tag bate com o token do pedido.
         */
        fun onSecureFrame(bitmap: Bitmap, cursorNx: Float, cursorNy: Float, tag: Long) {
            onFrame(bitmap, cursorNx, cursorNy)
        }
        fun onCursor(cursorNx: Float, cursorNy: Float)
        fun onStats(fps: Int, latencyMs: Int)

        /** Telemetria periodica do PC (MSG_STATS): fps real, encode, fila... */
        fun onDiagnostics(info: JSONObject) {}

        /** RTT de ida e volta de um evento discreto (clique/tecla/rolagem). */
        fun onInputLatency(ms: Int) {}

        /**
         * Retangulo (x, y, largura, altura) da janela em primeiro plano no PC,
         * normalizado para a captura (0..1). Usado pela mira do gamepad.
         * Servidor antigo nao manda: o app mantem o centro da tela.
         */
        fun onForegroundRect(rect: FloatArray) {}
        fun onError(message: String)
        fun onClosed()

        /** Queda de rede (nao e' recusa do servidor): vale tentar reconectar. */
        fun onDropped(message: String) = onError(message)

        /** Pareamento por QR concluido: guarde id+chave para as proximas conexoes. */
        fun onPaired(id: String, key: String, name: String) {}

        /** A chave do PC mudou (possivel MITM). Nao conecte sem acao do usuario. */
        fun onFingerprintMismatch(expected: String, actual: String) {}

        /**
         * Aviso nao fatal do servidor: "secure_desktop" (UAC/bloqueio/login) ou
         * "admin_window" (janela elevada). Servidores antigos nao mandam isso.
         *
         * `control` diz o que o PC permite agora: "none", "view" ou "input".
         * `uac` e' true quando o primeiro plano e' o consent.exe de verdade.
         */
        fun onWarning(
            kind: String,
            on: Boolean,
            control: String = "",
            uac: Boolean = false
        ) {}

        /**
         * O PC enfileirou arquivos para este aparelho. O app abre o canal de
         * arquivos (segunda conexao, mesma porta) para buscar as ofertas.
         * Servidores antigos nao mandam esta mensagem.
         */
        fun onFilesAvailable(count: Int, from: String) {}

        /** Texto recebido do PC (copiado la' ou resposta de "Pegar do PC"). */
        fun onClipboard(text: String) {}

        /** Erro/aviso do canal de area de transferencia. */
        fun onClipboardStatus(message: String) {}

        /**
         * Detalhes do `consent.exe` lidos pelo PC (UI Automation): programa,
         * editor, caminho e botoes reais. `can_decide=false` quer dizer que o
         * PC nao conseguiu reconhecer o pedido e o app deve continuar no
         * espelho (toque por coordenada), sem botoes de decisao.
         */
        fun onUacInfo(info: JSONObject) {}

        /** Resposta do PC a uma decisao de UAC enviada pelo app. */
        fun onUacResult(ok: Boolean, code: String, message: String) {}

        /**
         * Estado do som do PC. `on=false` com mensagem quer dizer que o PC nao
         * conseguiu capturar (sem dispositivo) ou parou no meio.
         */
        fun onAudioStatus(on: Boolean, message: String) {}

        /**
         * Fase 7: estado da aprovacao no PC (opt-in no servidor).
         * `state` = "pending" (aguardando clique no PC, com `timeoutSec` em
         * segundos) ou "approved". Servidor antigo nunca manda.
         */
        fun onApproval(state: String, timeoutSec: Int) {}
    }

    var listener: Listener? = null

    /**
     * O aparelho suporta H.264 (MediaCodec)? Definir antes de `start()`.
     * Sem isso, o HELLO nao anuncia `h264` e o servidor continua no JPEG.
     */
    @Volatile
    var offerH264 = false

    /**
     * O aparelho suporta HEVC/H.265 (MediaCodec)? Definir antes de `start()`.
     * Vai no HELLO como capacidade (`hevc_decode`); so' entra na lista
     * `video` junto com `data_saver` quando o usuario liga "Economia de dados".
     * Assim um servidor antigo nunca escolhe HEVC sozinho.
     */
    @Volatile
    var offerHevc = false

    /**
     * "Economia de dados" ligada? Pede HEVC no HELLO (`data_saver`) e inclui
     * `hevc` na lista de codecs. O servidor so' aceita com encoder HEVC por
     * hardware e aparelho que decodifica HEVC; senao mantem H.264.
     */
    @Volatile
    var dataSaver = false

    /** Sincronizar automaticamente a area de transferencia? Definir antes de `start()`. */
    @Volatile
    var clipAuto = true

    /**
     * Perfil "Latencia minima": manda o encoder sem fila extra (QSV
     * async_depth=1). Vai no HELLO; trocar depois usa `setLowLatency`.
     */
    @Volatile
    var lowLatency = false

    /**
     * Fase 1 (so' touchpad): reconectar com o video ja' desligado. Vai no HELLO
     * como `video_off`; servidor antigo ignora e manda video normal (o app
     * detecta pelo SCREEN e desliga o modo com o aviso de atualizacao).
     */
    @Volatile
    var videoOff = false

    private data class PendingVideoConfig(
        val width: Int,
        val height: Int,
        val csd: ByteArray,
        val codec: String
    )

    // Sink de video: o `pendingConfig` guarda o CSD que chegou antes do
    // TextureView existir; o app reaplica ao anexar o decoder.
    private val videoLock = Any()
    private var videoSink: VideoSink? = null
    private var pendingConfig: PendingVideoConfig? = null
    private var lastVideoCursor: Pair<Float, Float>? = null

    @Volatile
    private var running = false
    private var socket: Socket? = null
    private var out: DataOutputStream? = null
    private val queue = LinkedBlockingQueue<ByteArray>()

    private var reader: Thread? = null
    private var writer: Thread? = null
    private var pinger: Thread? = null
    private var mover: Thread? = null

    // Movimento agrupado por ~8 ms na thread `lc-move`. O movimento relativo
    // (touchpad) SOMA os deltas: guardar so' o ultimo evento descartava o
    // deslocamento dos eventos que chegavam entre dois flushes e o cursor
    // parecia lento/travado. Cliques/teclas/roleta fazem flush antes de sair
    // para preservar a ordem (mover -> clicar).
    private val inputLock = Any()
    private val pendingMove = MoveQueue()

    // Audio do PC (Opus -> PCM no AudioTrack). Ligado por pedido do usuario.
    private val audioLock = Any()
    private var audio: AudioPlayer? = null
    @Volatile
    private var audioOn = false

    private val framePending = AtomicBoolean(false)
    private var bufA: Bitmap? = null
    private var bufB: Bitmap? = null
    private var useA = true

    private var fpsFrames = 0
    private var fpsMark = 0L
    private var latency = 0
    @Volatile
    private var handshakeDone = false

    val isRunning: Boolean get() = running

    // ------------------------------------------------------------ ciclo de vida

    fun start() {
        if (running) return
        running = true
        fpsMark = SystemClock.elapsedRealtime()
        reader = Thread({ runLoop() }, "lc-reader").apply {
            isDaemon = true
            start()
        }
    }

    fun stop() {
        running = false
        queue.clear()
        stopAudio()
        audioOn = false
        synchronized(videoLock) {
            videoSink = null
        }
        try {
            socket?.close()
        } catch (_: Exception) {
        }
        writer?.interrupt()
        pinger?.interrupt()
        mover?.interrupt()
        synchronized(inputLock) {
            pendingMove.clear()
        }
    }

    private fun runLoop() {
        var s: Socket? = null
        try {
            if (Build.VERSION.SDK_INT < Build.VERSION_CODES.Q) {
                throw IOException("TLS 1.3 exige Android 10 ou mais novo")
            }

            val tls = openTls()
            s = tls
            socket = tls

            val input = DataInputStream(BufferedInputStream(tls.getInputStream(), 512 * 1024))
            out = DataOutputStream(BufferedOutputStream(tls.getOutputStream(), 32 * 1024))

            // 1) desafio: nonce novo por conexao (impede reaproveitar o MAC)
            val challenge = readChallenge(input) ?: return

            val nonce = LocalCrypto.base64Decode(challenge.getString("nonce"))

            writer = Thread({ writeLoop() }, "lc-writer").apply {
                isDaemon = true
                start()
            }

            // 2) HELLO: PIN, token de pareamento ou chave do aparelho.
            //    Nenhum segredo e enviado: so o HMAC do nonce.
            //    v5 anuncia H.264/JPEG e a capacidade de decodificar HEVC;
            //    `hevc` em `video` e `data_saver` so' com "Economia de dados"
            //    ligada (servidor antigo continua em H.264; novo so' usa HEVC
            //    a pedido). Apps/servidores antigos ignoram os campos extras.
            val videoCodecs = JSONArray()
            if (offerHevc && dataSaver) videoCodecs.put("hevc")
            if (offerH264) videoCodecs.put("h264")
            videoCodecs.put("jpeg")
            val hello = JSONObject()
                .put("v", 5)
                .put("name", Build.MODEL)
                .put("width", width)
                .put("quality", quality)
                .put("fps", fps)
                .put("bitrate", bitrate)
                .put("video", videoCodecs)
                .put("hevc_decode", offerHevc)
                .put("data_saver", dataSaver && offerHevc)
                .put("clip", true)
                .put("clip_auto", clipAuto)
                .put("latency", if (lowLatency) "min" else "normal")
                // Fase 1: quadros do UAC com tag do pedido atual. Servidor
                // antigo ignora; app antigo nao anuncia e segue no formato velho.
                .put("secure_frame_tag", true)
            if (videoOff) hello.put("video_off", true)

            val token = pairToken
            val savedId = deviceId
            val savedKey = deviceKey
            when {
                !token.isNullOrEmpty() -> {
                    val raw = token.toByteArray(Charsets.UTF_8)
                    hello.put("pid", Pairing.tokenId(token))
                    hello.put(
                        "mac",
                        LocalCrypto.base64Encode(LocalCrypto.hmacSha256(raw, nonce))
                    )
                }

                !savedId.isNullOrEmpty() && !savedKey.isNullOrEmpty() -> {
                    val raw = LocalCrypto.base64Decode(savedKey)
                    hello.put("device", savedId)
                    hello.put(
                        "mac",
                        LocalCrypto.base64Encode(LocalCrypto.hmacSha256(raw, nonce))
                    )
                }

                !pin.isNullOrEmpty() -> {
                    val salt = LocalCrypto.base64Decode(challenge.getString("salt"))
                    val iterations = challenge.optInt("iter", 210_000)
                    val key = LocalCrypto.pbkdf2Sha256(
                        pin.toByteArray(Charsets.UTF_8), salt, iterations, 32
                    )
                    hello.put(
                        "mac",
                        LocalCrypto.base64Encode(LocalCrypto.hmacSha256(key, nonce))
                    )
                }

                else -> throw IOException("sem PIN e sem pareamento: use o QR do PC")
            }
            sendJson(TYPE_HELLO, hello)

            // so mede latencia depois do handshake, senao o ping chega antes do HELLO
            pinger = Thread({ pingLoop() }, "lc-ping").apply {
                isDaemon = true
                start()
            }
            mover = Thread({ moveLoop() }, "lc-move").apply {
                isDaemon = true
                start()
            }

            while (running) {
                val len = input.readInt()
                if (len < 1 || len > MAX_INCOMING) throw IOException("quadro invalido ($len)")
                val type = input.readUnsignedByte()
                val payload = ByteArray(len - 1)
                input.readFully(payload)

                when (type) {
                    TYPE_PAIR_OK -> {
                        val info = JSONObject(String(payload, Charsets.UTF_8))
                        val id = info.optString("id", "")
                        val key = info.optString("key", "")
                        if (id.isNotEmpty() && key.isNotEmpty()) {
                            val nome = info.optString("name", "")
                            post { listener?.onPaired(id, key, nome) }
                        }
                    }

                    TYPE_SCREEN -> {
                        val info = JSONObject(String(payload, Charsets.UTF_8))
                        val first = !handshakeDone
                        handshakeDone = true
                        post {
                            if (first) listener?.onConnected()
                            listener?.onScreenInfo(info)
                        }
                    }

                    TYPE_INFO -> {
                        val info = JSONObject(String(payload, Charsets.UTF_8))
                        // Aviso nao fatal: nao interrompe a conexao e e' ignorado
                        // por versoes antigas do app (que so olham "error").
                        if (info.has("warn")) {
                            val warn = info.optString("warn", "")
                            val on = info.optBoolean("on", false)
                            val control = info.optString("control", "")
                            val uac = info.optBoolean("uac", false)
                            val detalhe = info.optJSONObject("uac_req")
                            post {
                                listener?.onWarning(warn, on, control, uac)
                                // O aviso vem antes do detalhe: o app prepara o
                                // banner e so' depois mostra o cartao com os
                                // botoes.
                                if (on && uac && detalhe != null) {
                                    listener?.onUacInfo(detalhe)
                                }
                            }
                        }
                        // Fase 7: "exigir aprovacao no PC" (opt-in). O app
                        // antigo ignora estas mensagens e recebe o erro fatal
                        // se a conexao for negada.
                        if (info.optString("t", "") == "approval") {
                            val state = info.optString("state", "")
                            val timeout = info.optInt("timeout", 0)
                            post { listener?.onApproval(state, timeout) }
                        }
                        // Mira (Fase 2): janela do jogo pode mover/redimensionar.
                        if (info.optString("t", "") == "fg") {
                            val arr = info.optJSONArray("rect")
                            if (arr != null && arr.length() >= 4) {
                                val r = FloatArray(4) { arr.optDouble(it, 0.0).toFloat() }
                                post { listener?.onForegroundRect(r) }
                            }
                        }
                        val err = info.optString("error", "")
                        if (err.isNotEmpty()) {
                            post { listener?.onError(err) }
                            break
                        }
                    }

                    TYPE_VIDEO -> handleVideo(payload)

                    TYPE_VIDEO_SECURE -> handleVideoSecure(payload)

                    TYPE_UAC -> {
                        val msg = try {
                            JSONObject(String(payload, Charsets.UTF_8))
                        } catch (_: Exception) {
                            JSONObject()
                        }
                        when (msg.optString("t", "")) {
                            "info" -> {
                                val detalhe = msg.optJSONObject("info") ?: JSONObject()
                                post { listener?.onUacInfo(detalhe) }
                            }

                            "result" -> {
                                val ok = msg.optBoolean("ok", false)
                                val code = msg.optString("code", "")
                                val texto = msg.optString("msg", "")
                                post { listener?.onUacResult(ok, code, texto) }
                            }
                        }
                    }

                    TYPE_VIDEO_CONFIG -> handleVideoConfig(payload)

                    TYPE_VIDEO_H264 -> handleVideoH264(payload)

                    TYPE_AUDIO -> {
                        val player = synchronized(audioLock) { audio }
                        player?.feed(payload)
                    }

                    TYPE_AUDIO_CFG -> {
                        val cfg = try {
                            JSONObject(String(payload, Charsets.UTF_8))
                        } catch (_: Exception) {
                            JSONObject()
                        }
                        val ok = cfg.optBoolean("ok", false)
                        if (!ok) {
                            stopAudio()
                            audioOn = false
                            val erro = cfg.optString("error", "")
                            post {
                                listener?.onAudioStatus(
                                    false,
                                    erro.ifBlank { "O PC não conseguiu capturar o som" }
                                )
                            }
                        } else if (audioOn) {
                            val taxa = cfg.optInt("rate", 48_000)
                            val canais = cfg.optInt("ch", 2).coerceIn(1, 2)
                            stopAudio()
                            val player = AudioPlayer(taxa, canais) { mensagem ->
                                stopAudio()
                                audioOn = false
                                post { listener?.onAudioStatus(false, mensagem) }
                            }
                            synchronized(audioLock) { audio = player }
                            player.start()
                            post { listener?.onAudioStatus(true, "") }
                        }
                    }

                    TYPE_CURSOR -> {
                        if (payload.size >= 4) {
                            val nx = (((payload[0].toInt() and 0xFF) shl 8) or
                                (payload[1].toInt() and 0xFF)) / 65535f
                            val ny = (((payload[2].toInt() and 0xFF) shl 8) or
                                (payload[3].toInt() and 0xFF)) / 65535f
                            post { listener?.onCursor(nx, ny) }
                        }
                    }

                    TYPE_PONG -> {
                        val ts = try {
                            JSONObject(String(payload, Charsets.UTF_8)).optLong("ts", 0)
                        } catch (_: Exception) {
                            0
                        }
                        if (ts > 0) latency = (SystemClock.elapsedRealtime() - ts).toInt()
                    }

                    TYPE_STATS -> {
                        val info = try {
                            JSONObject(String(payload, Charsets.UTF_8))
                        } catch (_: Exception) {
                            JSONObject()
                        }
                        if (info.length() > 0) post { listener?.onDiagnostics(info) }
                    }

                    TYPE_INPUT_ACK -> {
                        val ts = try {
                            JSONObject(String(payload, Charsets.UTF_8)).optLong("ts", 0)
                        } catch (_: Exception) {
                            0
                        }
                        if (ts > 0) {
                            val ms = (SystemClock.elapsedRealtime() - ts)
                                .toInt().coerceAtLeast(0)
                            post { listener?.onInputLatency(ms) }
                        }
                    }

                    TYPE_FILES_AVAILABLE -> {
                        val info = try {
                            JSONObject(String(payload, Charsets.UTF_8))
                        } catch (_: Exception) {
                            JSONObject()
                        }
                        val count = info.optInt("count", 0)
                        val from = info.optString("from", "")
                        post { listener?.onFilesAvailable(count, from) }
                    }

                    TYPE_CLIP -> {
                        val info = try {
                            JSONObject(String(payload, Charsets.UTF_8))
                        } catch (_: Exception) {
                            JSONObject()
                        }
                        if (info.has("text")) {
                            val texto = info.optString("text", "")
                            post { listener?.onClipboard(texto) }
                        }
                        val erro = info.optString("error", "")
                        if (erro.isNotEmpty()) {
                            post { listener?.onClipboardStatus(erro) }
                        } else if (info.optBoolean("empty", false)) {
                            post { listener?.onClipboardStatus("O PC esta' sem texto copiado") }
                        }
                    }
                }
            }
        } catch (e: Exception) {
            val pinFailure = findPinningFailure(e)
            if (running) {
                if (pinFailure != null) {
                    post { listener?.onFingerprintMismatch(pinFailure.expected, pinFailure.actual) }
                } else {
                    // IOException "pura" e' recusa nossa (sem PIN, TLS 1.3...): nao adianta tentar de novo.
                    if (e.javaClass == IOException::class.java) {
                        post { listener?.onError(describe(e, host)) }
                    } else {
                        post { listener?.onDropped(describe(e, host)) }
                    }
                }
            }
        } finally {
            running = false
            audioOn = false
            stopAudio()
            try {
                s?.close()
            } catch (_: Exception) {
            }
            queue.clear()
            post { listener?.onClosed() }
        }
    }

    /** Abre o socket TLS 1.3 com pinning da SPKI. */
    private fun openTls(): SSLSocket {
        val ssl = tlsContext(expectedFingerprint, host).socketFactory.createSocket() as SSLSocket
        ssl.tcpNoDelay = true
        ssl.receiveBufferSize = 1 shl 20
        ssl.connect(InetSocketAddress(host, port), 6000)
        ssl.soTimeout = 15000
        val params = ssl.sslParameters
        params.protocols = arrayOf("TLSv1.3")
        ssl.sslParameters = params
        ssl.startHandshake()
        return ssl
    }

    /** Le a primeira mensagem: o desafio (ou um erro, como bloqueio por IP). */
    private fun readChallenge(input: DataInputStream): JSONObject? {
        while (running) {
            val len = input.readInt()
            if (len < 1 || len > MAX_INCOMING) throw IOException("mensagem invalida ($len)")
            val type = input.readUnsignedByte()
            val payload = ByteArray(len - 1)
            input.readFully(payload)

            when (type) {
                TYPE_CHALLENGE -> {
                    val challenge = JSONObject(String(payload, Charsets.UTF_8))
                    if (!challenge.optBoolean("auth", true)) {
                        throw IOException("o PC nao tem PIN configurado")
                    }
                    return challenge
                }

                TYPE_INFO -> {
                    val info = JSONObject(String(payload, Charsets.UTF_8))
                    post { listener?.onError(info.optString("error", "erro do servidor")) }
                    return null
                }

                else -> throw IOException("resposta inesperada do servidor (0x%02x)".format(type))
            }
        }
        return null
    }

    private fun writeLoop() {
        try {
            while (running) {
                val first = queue.poll(500, TimeUnit.MILLISECONDS) ?: continue
                val o = out ?: break
                // Escreve tudo o que ja' esta' na fila e faz um unico flush:
                // rajadas de entrada/cursor viram um write por lote.
                o.write(first)
                var proximo = queue.poll()
                while (proximo != null) {
                    o.write(proximo)
                    proximo = queue.poll()
                }
                o.flush()
            }
        } catch (_: Exception) {
            // socket fechado: a thread de leitura avisa a Activity
        }
    }

    /** Drena o movimento pendente a cada ~8 ms (125 Hz maximo). */
    private fun moveLoop() {
        while (running) {
            try {
                Thread.sleep(8)
            } catch (_: InterruptedException) {
                return
            }
            if (!running) return
            flushMove()
        }
    }

    private fun pingLoop() {
        while (running) {
            try {
                Thread.sleep(700)
            } catch (_: InterruptedException) {
                return
            }
            if (!running) return
            // O RTT medido aqui volta junto do ping apenas para o diagnostico
            // (o servidor nao muda a qualidade sozinho: o usuario decide).
            val ms = latency
            val extra = if (ms > 0) ",\"rtt\":$ms" else ""
            sendInput("{\"t\":\"ping\",\"ts\":${SystemClock.elapsedRealtime()}$extra}")
            try {
                Thread.sleep(1500)
            } catch (_: InterruptedException) {
                return
            }
        }
    }

    // ------------------------------------------------------------ video

    private fun handleVideo(payload: ByteArray) {
        if (payload.size < 8) return
        val cx = (((payload[0].toInt() and 0xFF) shl 8) or (payload[1].toInt() and 0xFF)) / 65535f
        val cy = (((payload[2].toInt() and 0xFF) shl 8) or (payload[3].toInt() and 0xFF)) / 65535f

        if (framePending.get()) return

        val bmp = decode(payload, 4, payload.size - 4) ?: return
        if (framePending.compareAndSet(false, true)) {
            post {
                listener?.onFrame(bmp, cx, cy)
                framePending.set(false)
            }
        }

        fpsFrames++
        countStats()
    }

    /** Quadro seguro do UAC: 2 bytes cursorX + 2 cursorY + 8 bytes tag + JPEG. */
    private fun handleVideoSecure(payload: ByteArray) {
        if (payload.size <= 12) return
        val cx = (((payload[0].toInt() and 0xFF) shl 8) or (payload[1].toInt() and 0xFF)) / 65535f
        val cy = (((payload[2].toInt() and 0xFF) shl 8) or (payload[3].toInt() and 0xFF)) / 65535f
        var tag = 0L
        for (i in 4 until 12) {
            tag = (tag shl 8) or (payload[i].toLong() and 0xFFL)
        }

        if (framePending.get()) return

        val bmp = decode(payload, 12, payload.size - 12) ?: return
        if (framePending.compareAndSet(false, true)) {
            post {
                listener?.onSecureFrame(bmp, cx, cy, tag)
                framePending.set(false)
            }
        }

        if (!videoOff) countStats()
    }

    private fun handleVideoConfig(payload: ByteArray) {
        if (payload.size < 5) return
        val w = (((payload[0].toInt() and 0xFF) shl 8) or (payload[1].toInt() and 0xFF))
        val h = (((payload[2].toInt() and 0xFF) shl 8) or (payload[3].toInt() and 0xFF))
        if (w < 16 || h < 16) return
        // H.264 mantem o formato historico: CSD comeca em 0x00 (start code).
        // HEVC (so' para apps que anunciaram "hevc") traz o marcador 0x01.
        var codec = "h264"
        var offset = 4
        if ((payload[4].toInt() and 0xFF) == 1) {
            if (payload.size < 6) return
            codec = "hevc"
            offset = 5
        }
        if (payload.size <= offset) return
        val csd = payload.copyOfRange(offset, payload.size)
        synchronized(videoLock) {
            pendingConfig = PendingVideoConfig(w, h, csd, codec)
            videoSink?.onVideoConfig(w, h, csd, codec)
        }
    }

    private fun handleVideoH264(payload: ByteArray) {
        // header: 2 bytes cursorX + 2 cursorY + 1 flags + Annex-B
        if (payload.size < 6) return
        val cx = (((payload[0].toInt() and 0xFF) shl 8) or (payload[1].toInt() and 0xFF)) / 65535f
        val cy = (((payload[2].toInt() and 0xFF) shl 8) or (payload[3].toInt() and 0xFF)) / 65535f
        val keyframe = (payload[4].toInt() and 0x01) != 0
        val data = payload.copyOfRange(5, payload.size)

        synchronized(videoLock) {
            videoSink?.onVideoFrame(data, keyframe)
        }

        val anterior = lastVideoCursor
        if (anterior == null || anterior.first != cx || anterior.second != cy) {
            lastVideoCursor = cx to cy
            post { listener?.onCursor(cx, cy) }
        }
        countStats()
    }

    private fun countStats() {
        fpsFrames++
        val now = SystemClock.elapsedRealtime()
        if (now - fpsMark >= 1000) {
            val value = (fpsFrames * 1000f / (now - fpsMark)).toInt()
            fpsFrames = 0
            fpsMark = now
            val ms = latency
            post { listener?.onStats(value, ms) }
        }
    }

    // ------------------------------------------------------------ sink de video

    /**
     * Anexa o decoder (quando o TextureView fica pronto). Se o servidor ja
     * mandou o VIDEO_CONFIG, ele e' reaplicado aqui; em seguida pedimos um IDR
     * para o decoder comecar de um keyframe.
     */
    fun attachVideoSink(sink: VideoSink) {
        synchronized(videoLock) {
            videoSink = sink
            pendingConfig?.let { p ->
                sink.onVideoConfig(p.width, p.height, p.csd, p.codec)
            }
        }
        requestKeyframe()
    }

    fun detachVideoSink() {
        synchronized(videoLock) {
            videoSink = null
            lastVideoCursor = null
        }
    }

    /** Pede um keyframe (IDR) ao PC: usado ao (re)abrir o decoder. */
    fun requestKeyframe() {
        sendInput("{\"t\":\"key\"}")
    }

    /** Pede ao servidor para voltar ao JPEG (decoder recusou o stream). */
    fun requestJpeg() {
        videoOff = false
        sendInput("{\"t\":\"r\",\"video\":\"jpeg\"}")
    }

    /** Pede ao servidor para voltar ao H.264 (padrao, sem "Economia de dados"). */
    fun requestH264() {
        videoOff = false
        sendInput("{\"t\":\"r\",\"video\":\"h264\"}")
    }

    /** Pede ao servidor HEVC ("Economia de dados"); o servidor valida hardware/app. */
    fun requestHevc() {
        videoOff = false
        sendInput("{\"t\":\"r\",\"video\":\"hevc\"}")
    }

    /**
     * Fase 1: modo so' touchpad. O servidor para de capturar/codificar/enviar
     * video e confirma no SCREEN (`codec:"off"` + `video_off_ok:true`).
     */
    fun requestVideoOff() {
        videoOff = true
        sendInput("{\"t\":\"r\",\"video\":\"off\"}")
    }

    /** Sai do modo so' touchpad voltando ao codec escolhido (sem reconectar). */
    fun requestVideoOn(codec: String) {
        val escolha = when (codec) {
            "hevc", "jpeg" -> codec
            else -> "h264"
        }
        videoOff = false
        sendInput("{\"t\":\"r\",\"video\":\"$escolha\"}")
    }

    /** "Ver tela" do UAC no modo so' touchpad (servidor manda so' tela segura). */
    fun setViewSecure(on: Boolean) {
        sendInput("{\"t\":\"r\",\"view_secure\":${if (on) "true" else "false"}}")
    }

    /**
     * Liga/desliga o som do PC nesta sessao.
     *
     * O audio so' comeca depois que o PC confirma a captura (`onAudioStatus`);
     * desligar fecha a captura na hora e o servidor para de enviar pacotes.
     */
    fun setAudio(on: Boolean) {
        if (on == audioOn) return
        audioOn = on
        sendInput(if (on) "{\"t\":\"audio\",\"on\":true}" else "{\"t\":\"audio\",\"on\":false}")
        if (!on) stopAudio()
    }

    private fun stopAudio() {
        val player = synchronized(audioLock) {
            val atual = audio
            audio = null
            atual
        }
        player?.stop()
    }

    /**
     * Pede ao PC uma nova leitura do UAC (programa/editor/botoes reais).
     * O PC responde com `onUacInfo`; servidores antigos ignoram o pedido.
     */
    fun requestUac() {
        sendJson(TYPE_UAC, JSONObject().put("t", "refresh"))
    }

    /**
     * Envia a decisao do usuario para o UAC atual.
     *
     * `token` e' o identificador do pedido que o app mostrou: se o PC ja'
     * estiver com outro prompt aberto, a decisao e' recusada. A acao no PC e'
     * o botao real do Windows (InvokePattern), nunca um toque por coordenada.
     */
    fun decideUac(approve: Boolean, token: String) {
        if (token.isEmpty()) return
        sendJson(
            TYPE_UAC,
            JSONObject()
                .put("t", "decide")
                .put("approve", approve)
                .put("token", token)
        )
    }

    private fun decode(data: ByteArray, offset: Int, length: Int): Bitmap? {
        val reuse = if (useA) bufA else bufB
        val opts = BitmapFactory.Options().apply {
            inPreferredConfig = Bitmap.Config.ARGB_8888
            inMutable = true
            inTempStorage = ByteArray(16 * 1024)
            if (reuse != null && !reuse.isRecycled) inBitmap = reuse
        }
        var bmp: Bitmap? = try {
            BitmapFactory.decodeByteArray(data, offset, length, opts)
        } catch (_: IllegalArgumentException) {
            opts.inBitmap = null
            BitmapFactory.decodeByteArray(data, offset, length, opts)
        } ?: return null

        if (useA) bufA = bmp else bufB = bmp
        useA = !useA
        return bmp
    }

    // ------------------------------------------------------------ entrada

    private fun sendInput(json: String) {
        synchronized(inputLock) {
            // Ordem: o movimento pendente sai antes de um clique/tecla/roleta.
            flushMoveLocked()
            sendInputNow(json)
        }
    }

    private fun sendInputNow(json: String) {
        sendFrame(TYPE_INPUT, json.toByteArray(Charsets.UTF_8))
    }

    private fun flushMove() {
        synchronized(inputLock) {
            flushMoveLocked()
        }
    }

    /** Chamado com `inputLock` preso. */
    private fun flushMoveLocked() {
        pendingMove.drain(
            onAbs = { x, y -> sendInputNow("{\"t\":\"m\",\"x\":$x,\"y\":$y}") },
            onRel = { dx, dy -> sendInputNow("{\"t\":\"mr\",\"dx\":$dx,\"dy\":$dy}") }
        )
    }

    private fun sendJson(type: Int, obj: JSONObject) {
        sendFrame(type, obj.toString().toByteArray(Charsets.UTF_8))
    }

    private fun sendFrame(type: Int, payload: ByteArray) {
        // Antes do handshake so o HELLO pode sair: o servidor recusa outra primeira mensagem
        // (acontece na reconexao, quando a tela ainda manda toques para o cliente novo).
        if (type != TYPE_HELLO && (!running || !handshakeDone)) return
        val buf = ByteBuffer.allocate(5 + payload.size)
        buf.putInt(1 + payload.size)
        buf.put(type.toByte())
        buf.put(payload)
        queue.offer(buf.array())
        if (queue.size > 400) queue.clear()
    }

    fun moveAbs(nx: Float, ny: Float) {
        synchronized(inputLock) {
            pendingMove.addAbs(nx, ny)
        }
    }

    fun moveRel(dx: Float, dy: Float) {
        synchronized(inputLock) {
            pendingMove.addRel(dx, dy)
        }
    }

    fun button(btn: String, down: Boolean) {
        sendInput("{\"t\":\"b\",\"btn\":\"$btn\",\"down\":$down,\"ts\":${SystemClock.elapsedRealtime()}}")
    }

    fun click(btn: String, count: Int) {
        sendInput("{\"t\":\"c\",\"btn\":\"$btn\",\"count\":$count,\"ts\":${SystemClock.elapsedRealtime()}}")
    }

    fun scroll(dy: Float, dx: Float) {
        sendInput("{\"t\":\"s\",\"dy\":$dy,\"dx\":$dx}")
    }

    fun key(key: String, mods: List<String>) {
        val modsJson = mods.joinToString(",") { "\"$it\"" }
        sendInput("{\"t\":\"k\",\"key\":\"$key\",\"mods\":[$modsJson],\"ts\":${SystemClock.elapsedRealtime()}}")
    }

    /**
     * Tecla fisica segurada/solta pelo gamepad (Fase 1). O PC segura a tecla
     * ate' chegar o up, o `rel` ou o watchdog do servidor (sessao caiu).
     */
    fun keyHold(key: String, down: Boolean) {
        sendInput("{\"t\":\"kh\",\"key\":\"$key\",\"down\":$down,\"ts\":${SystemClock.elapsedRealtime()}}")
    }

    /** Solta no PC tudo o que a sessao segurou (teclas e botoes do gamepad). */
    fun releaseInputs() {
        sendInput("{\"t\":\"rel\"}")
    }

    /**
     * Macro (atalho personalizado): a sequencia inteira vai em uma mensagem e
     * o PC executa os passos em ordem, sem o jitter da rede entre eles.
     */
    fun macro(steps: JSONArray) {
        sendInput("{\"t\":\"macro\",\"s\":${steps}}")
    }

    fun text(value: String) {
        val escaped = value
            .replace("\\", "\\\\")
            .replace("\"", "\\\"")
            .replace("\n", "\\n")
            .replace("\r", "\\r")
            .replace("\t", "\\t")
        sendInput("{\"t\":\"kt\",\"text\":\"$escaped\",\"ts\":${SystemClock.elapsedRealtime()}}")
    }

    fun configure(newWidth: Int, newQuality: Int, newFps: Int, newBitrate: Int) {
        width = newWidth
        quality = newQuality
        fps = newFps
        bitrate = newBitrate
        sendInput(
            "{\"t\":\"r\",\"width\":$newWidth,\"quality\":$newQuality," +
                "\"fps\":$newFps,\"bitrate\":$newBitrate}"
        )
    }

    fun selectMonitor(index: Int) {
        sendInput("{\"t\":\"mon\",\"i\":$index}")
    }

    /** Pede ao PC para apagar/acender o monitor fisico (a sessao continua). */
    fun setDisplay(off: Boolean) {
        sendInput("{\"t\":\"display\",\"off\":$off}")
    }

    /** Liga/desliga o perfil "Latencia minima" do encoder na sessao. */
    fun applyLowLatency(on: Boolean) {
        lowLatency = on
        val perfil = if (on) "min" else "normal"
        sendInput("{\"t\":\"r\",\"latency\":\"$perfil\"}")
    }

    // ------------------------------------------------ area de transferencia

    /** Envia texto do celular para o clipboard do PC (limite de 16 KiB). */
    fun sendClipboard(texto: String): Boolean {
        if (texto.toByteArray(Charsets.UTF_8).size > MAX_CLIP_BYTES) {
            post { listener?.onClipboardStatus("texto grande demais") }
            return false
        }
        sendJson(TYPE_CLIP, JSONObject().put("text", texto))
        return true
    }

    /** Pede ao PC o texto que esta' copiado la'. */
    fun pullClipboard() {
        sendJson(TYPE_CLIP, JSONObject().put("pull", true))
    }

    /** Liga/desliga a sincronizacao automatica nos dois sentidos. */
    fun applyClipAuto(on: Boolean) {
        clipAuto = on
        sendJson(TYPE_CLIP, JSONObject().put("auto", on))
    }

    // ------------------------------------------------------------ util

    private val main = Handler(Looper.getMainLooper())

    private fun post(block: () -> Unit) {
        main.post(block)
    }

    companion object {
        const val TYPE_VIDEO = 0x01
        const val TYPE_SCREEN = 0x02
        const val TYPE_CURSOR = 0x03
        const val TYPE_HELLO = 0x10
        const val TYPE_INPUT = 0x11
        const val TYPE_INFO = 0x12
        const val TYPE_PING = 0x13
        const val TYPE_PONG = 0x14
        const val TYPE_CHALLENGE = 0x15
        const val TYPE_PAIR_OK = 0x16
        const val TYPE_VIDEO_H264 = 0x17
        const val TYPE_VIDEO_CONFIG = 0x18
        const val TYPE_CLIP = 0x1A
        const val TYPE_UAC = 0x1B
        const val TYPE_AUDIO = 0x1C
        const val TYPE_AUDIO_CFG = 0x1D
        const val TYPE_STATS = 0x1E
        const val TYPE_INPUT_ACK = 0x1F
        const val TYPE_FILES_AVAILABLE = 0x28
        const val TYPE_VIDEO_SECURE = 0x29

        private const val MAX_INCOMING = 16 * 1024 * 1024
        private const val MAX_CLIP_BYTES = 16 * 1024

        internal fun tlsContext(expected: String?, host: String? = null): SSLContext {
            val ctx = SSLContext.getInstance("TLS")
            ctx.init(null, arrayOf(PinningTrustManager(expected, host)), SecureRandom())
            return ctx
        }

        /**
         * Conecta so para ler a SPKI do servidor (primeiro pareamento).
         * Nao autentica e nao envia nada.
         */
        fun probe(host: String, port: Int, timeoutMs: Int = 6000): String {
            if (Build.VERSION.SDK_INT < Build.VERSION_CODES.Q) {
                throw IOException("TLS 1.3 exige Android 10 ou mais novo")
            }
            val ssl = tlsContext(null, host).socketFactory.createSocket() as SSLSocket
            try {
                ssl.connect(InetSocketAddress(host, port), timeoutMs)
                ssl.soTimeout = timeoutMs
                val params = ssl.sslParameters
                params.protocols = arrayOf("TLSv1.3")
                ssl.sslParameters = params
                ssl.startHandshake()
                val cert = ssl.session.peerCertificates.firstOrNull() as? X509Certificate
                    ?: throw IOException("o PC nao apresentou certificado")
                return LocalCrypto.spkiFingerprint(cert)
            } finally {
                try {
                    ssl.close()
                } catch (_: Exception) {
                }
            }
        }

        private fun findPinningFailure(error: Throwable): PinningException? {
            var atual: Throwable? = error
            var depth = 0
            while (atual != null && depth < 8) {
                if (atual is PinningException) return atual
                atual = atual.cause
                depth++
            }
            return null
        }

        /** Traduz a falha de rede para algo que o usuario entenda (sem culpar o Tailscale). */
        fun describe(e: Exception, host: String): String = when (e) {
            is java.net.SocketTimeoutException ->
                "o PC nao respondeu (tempo esgotado)"
            is java.net.ConnectException ->
                "conexao recusada: o servidor esta rodando no PC?"
            is java.net.NoRouteToHostException ->
                "endereco inalcancavel: IP errado ou aparelho em outra rede"
            is java.net.UnknownHostException ->
                "endereco invalido: ${e.message ?: host}"
            is javax.net.ssl.SSLHandshakeException -> {
                val detalhe = e.cause?.message ?: e.message.orEmpty()
                if (detalhe.contains("protocol", true) || detalhe.contains("TLS", true))
                    "o PC nao aceitou TLS 1.3 (servidor atualizado e Android 10+)"
                else
                    "falha no TLS: ${detalhe.ifEmpty { "handshake" }}"
            }
            is javax.net.ssl.SSLException ->
                "falha no TLS: ${e.message ?: "conexao segura"}"
            is java.net.SocketException -> {
                val m = e.message.orEmpty()
                if (m.contains("reset", true) || m.contains("abort", true))
                    "o PC encerrou a conexao"
                else
                    m.ifEmpty { "conexao interrompida" }
            }
            else -> e.message ?: e.javaClass.simpleName
        }
    }
}
