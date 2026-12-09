// SPDX-License-Identifier: AGPL-3.0-or-later
package io.github.gabriewg.poltergeist

import android.content.ContentValues
import android.content.Context
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.os.Handler
import android.os.Looper
import android.os.StatFs
import android.os.SystemClock
import android.provider.DocumentsContract
import android.provider.MediaStore
import android.provider.OpenableColumns
import android.webkit.MimeTypeMap
import org.json.JSONObject
import java.io.BufferedInputStream
import java.io.BufferedOutputStream
import java.io.DataInputStream
import java.io.DataOutputStream
import java.io.File
import java.io.FileOutputStream
import java.io.IOException
import java.net.InetSocketAddress
import java.net.Socket
import java.security.MessageDigest
import java.security.SecureRandom
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import javax.net.ssl.SSLSocket

/**
 * Canal de arquivos do Poltergeist (Android).
 *
 * E' uma SEGUNDA conexao TLS na mesma porta do controle, autenticada com o
 * mesmo CHALLENGE/HELLO e `"purpose":"files"`. O video e os toques continuam na
 * conexao principal: uma transferencia grande nao atrasa o controle remoto.
 *
 * O protocolo (framing [4 bytes tamanho][1 byte tipo]) e' o mesmo do
 * `server/files.py`:
 *
 *   0x19 READY    JSON {ok,max,chunk,rate,dir,resume}
 *   0x20 OFFER    JSON {id,name,size,mtime,batch,index,total}
 *   0x21 ACCEPT   JSON {id,offset}   offset < 0 = recusado
 *   0x22 DATA     [id 4B][seq 4B][dados]  (64 KiB)
 *   0x23 ACK      JSON {id,received} (cumulativo)
 *   0x24 END      JSON {id,sha256}
 *   0x25 RESULT   JSON {id,ok,saved,error}
 *   0x26 CANCEL   JSON {id,reason}
 *
 * Recebimento: grava `.part` no armazenamento privado do app (retomavel por
 * nome+tamanho+mtime), confere o SHA-256 e so' entao copia para
 * `Download/Poltergeist` via MediaStore. Envio: le a URI do SAF e envia em
 * blocos, respeitando a janela de ACKs (o PC freia atrasando o ACK).
 */
class FileClient(
    private val context: Context,
    private val host: String,
    private val port: Int,
    private val pin: String?,
    private val expectedFingerprint: String?,
    private val pairToken: String? = null,
    private val deviceId: String? = null,
    private val deviceKey: String? = null
) {

    data class Ready(
        val max: Long,
        val chunk: Int,
        val rate: Long,
        val dir: String,
        val resume: Boolean
    )

    data class Offer(
        val id: Int,
        val name: String,
        val size: Long,
        val mtime: Long,
        val batch: Long,
        val index: Int,
        val total: Int
    )

    /** Arquivo escolhido no SAF, com os metadados que o protocolo exige. */
    data class Picked(
        val uri: Uri,
        val name: String,
        val size: Long,
        val mtime: Long
    )

    interface Listener {
        fun onReady(ready: Ready)

        /** O PC ofereceu um lote: a Activity pergunta ao usuario. */
        fun onOffers(batch: Long, from: String, offers: List<Offer>)

        fun onProgress(sending: Boolean, name: String, done: Long, total: Long)
        fun onSaved(name: String, size: Long)
        fun onSent(name: String, size: Long)
        fun onBatchDone(sending: Boolean, ok: Boolean)
        fun onError(message: String)
        fun onClosed()
    }

    var listener: Listener? = null

    @Volatile
    private var running = false

    @Volatile
    private var ready: Ready? = null

    @Volatile
    private var handshakeDone = false

    private var socket: Socket? = null
    private var output: DataOutputStream? = null
    private var reader: Thread? = null
    private var writer: Thread? = null
    private var sender: Thread? = null
    private val queue = LinkedBlockingQueue<ByteArray>()

    private val main = Handler(Looper.getMainLooper())

    // Recebimento (PC -> celular)
    private val lock = Any()
    private val inBatches = HashMap<Long, MutableList<Offer>>()
    private val awaiting = HashMap<Long, List<Offer>>()
    private val incoming = HashMap<Int, Incoming>()
    private val cancelledOffers = HashSet<Int>()

    private class Incoming(
        val offer: Offer,
        val part: File,
        val stream: FileOutputStream,
        val digest: MessageDigest,
        var received: Long,
        var lastAck: Long,
        var lastPosted: Long = received,
        var finished: Boolean = false
    )

    // Envio (celular -> PC)
    private val outLock = Object()
    private var outFiles: List<Picked> = emptyList()
    private var outIds: Set<Int> = emptySet()
    private val outAccepted = HashMap<Int, Long>()
    private val outRefused = HashMap<Int, String>()
    private val outAcked = HashMap<Int, Long>()
    private val outResults = HashMap<Int, JSONObject>()
    private val outCancelled = HashSet<Int>()
    private var outPending = 0
    private var sending = false

    val isReady: Boolean get() = ready != null

    /** Transferencia em andamento (nao convem derrubar o canal agora). */
    val isBusy: Boolean
        get() = synchronized(outLock) { sending } ||
            synchronized(lock) {
                incoming.isNotEmpty() || awaiting.isNotEmpty() || inBatches.isNotEmpty()
            }

    // ------------------------------------------------------------ ciclo de vida

    fun start() {
        if (running) return
        running = true
        cleanupParts()
        reader = Thread({ runLoop() }, "pg-files").apply {
            isDaemon = true
            start()
        }
    }

    fun stop() {
        running = false
        ready = null
        try {
            socket?.close()
        } catch (_: Exception) {
        }
        writer?.interrupt()
        sender?.interrupt()
        synchronized(outLock) { outLock.notifyAll() }
        queue.clear()
        // Fecha os .part abertos, mas NAO apaga: na proxima conexao a
        // transferencia retoma do ponto salvo.
        val abertos = synchronized(lock) {
            val lista = incoming.values.toList()
            incoming.clear()
            awaiting.clear()
            inBatches.clear()
            cancelledOffers.clear()
            lista
        }
        for (inc in abertos) {
            synchronized(inc) {
                inc.finished = true
                try {
                    inc.stream.flush()
                    inc.stream.close()
                } catch (_: IOException) {
                }
            }
        }
    }

    // ------------------------------------------------------------ conexao

    private fun runLoop() {
        var s: Socket? = null
        try {
            if (Build.VERSION.SDK_INT < Build.VERSION_CODES.Q) {
                throw IOException("TLS 1.3 exige Android 10 ou mais novo")
            }
            val tls = RemoteClient.tlsContext(expectedFingerprint)
                .socketFactory.createSocket() as SSLSocket
            s = tls
            socket = tls
            tls.tcpNoDelay = true
            tls.receiveBufferSize = 1 shl 20
            tls.connect(InetSocketAddress(host, port), 8000)
            tls.soTimeout = 20000
            val params = tls.sslParameters
            params.protocols = arrayOf("TLSv1.3")
            tls.sslParameters = params
            tls.startHandshake()

            val input = DataInputStream(BufferedInputStream(tls.inputStream, 512 * 1024))
            output = DataOutputStream(BufferedOutputStream(tls.outputStream, 64 * 1024))

            val challenge = readChallenge(input)
            // Depois do desafio nao ha timeout de leitura: o PC pode levar ate
            // 2 min para o usuario responder a uma oferta. Quem encerra o canal
            // ocioso e' o proprio servidor; stop() fecha o socket.
            tls.soTimeout = 0
            val nonce = LocalCrypto.base64Decode(challenge.getString("nonce"))

            val hello = JSONObject()
                .put("v", 4)
                .put("purpose", "files")
                .put("name", Build.MODEL)

            val token = pairToken
            val savedId = deviceId
            val savedKey = deviceKey
            when {
                !token.isNullOrEmpty() -> {
                    hello.put("pid", Pairing.tokenId(token))
                    hello.put(
                        "mac",
                        LocalCrypto.base64Encode(
                            LocalCrypto.hmacSha256(token.toByteArray(Charsets.UTF_8), nonce)
                        )
                    )
                }

                !savedId.isNullOrEmpty() && !savedKey.isNullOrEmpty() -> {
                    hello.put("device", savedId)
                    hello.put(
                        "mac",
                        LocalCrypto.base64Encode(
                            LocalCrypto.hmacSha256(LocalCrypto.base64Decode(savedKey), nonce)
                        )
                    )
                }

                !pin.isNullOrEmpty() -> {
                    val salt = LocalCrypto.base64Decode(challenge.getString("salt"))
                    val key = LocalCrypto.pbkdf2Sha256(
                        pin.toByteArray(Charsets.UTF_8), salt,
                        challenge.optInt("iter", 210_000), 32
                    )
                    hello.put(
                        "mac",
                        LocalCrypto.base64Encode(LocalCrypto.hmacSha256(key, nonce))
                    )
                }

                else -> throw IOException("sem PIN e sem pareamento: use o QR do PC")
            }

            val o = output ?: throw IOException("socket sem saida")
            o.write(frame(TYPE_HELLO, hello.toString().toByteArray(Charsets.UTF_8)))
            o.flush()
            handshakeDone = true

            writer = Thread({ writeLoop() }, "pg-files-w").apply {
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
                    TYPE_FILE_READY -> onReady(payload)
                    TYPE_FILE_OFFER -> onOffer(payload)
                    TYPE_FILE_DATA -> onData(payload)
                    TYPE_FILE_ACK -> onAck(payload)
                    TYPE_FILE_ACCEPT -> onAccept(payload)
                    TYPE_FILE_END -> onEnd(payload)
                    TYPE_FILE_RESULT -> onResult(payload)
                    TYPE_FILE_CANCEL -> onCancel(payload)
                }
            }
        } catch (e: Exception) {
            if (running) {
                // O PC encerra o canal ocioso sem aviso. Nesse caso o EOF e'
                // esperado e nao deve aparecer como erro para o usuario; so'
                // avisamos quando havia transferencia em andamento.
                if (!(e is java.io.EOFException && !isBusy)) {
                    post { listener?.onError(describe(e)) }
                }
            }
        } finally {
            running = false
            ready = null
            handshakeDone = false
            try {
                s?.close()
            } catch (_: Exception) {
            }
            queue.clear()
            synchronized(outLock) { outLock.notifyAll() }
            post { listener?.onClosed() }
        }
    }

    private fun readChallenge(input: DataInputStream): JSONObject {
        val len = input.readInt()
        if (len < 1 || len > MAX_INCOMING) throw IOException("mensagem invalida ($len)")
        val type = input.readUnsignedByte()
        val payload = ByteArray(len - 1)
        input.readFully(payload)
        return when (type) {
            TYPE_CHALLENGE -> {
                val ch = JSONObject(String(payload, Charsets.UTF_8))
                if (!ch.optBoolean("auth", true)) {
                    throw IOException("o PC nao tem PIN configurado")
                }
                ch
            }

            TYPE_INFO -> throw IOException(
                JSONObject(String(payload, Charsets.UTF_8))
                    .optString("error", "erro do servidor")
            )

            else -> throw IOException(
                "resposta inesperada do servidor (0x%02x)".format(type)
            )
        }
    }

    private fun writeLoop() {
        try {
            while (running) {
                val data = queue.poll(500, TimeUnit.MILLISECONDS) ?: continue
                val o = output ?: break
                o.write(data)
                o.flush()
            }
        } catch (_: Exception) {
            // socket fechado: o leitor avisa a Activity
        }
    }

    private fun sendJson(type: Int, obj: JSONObject) {
        sendFrame(type, obj.toString().toByteArray(Charsets.UTF_8))
    }

    private fun sendFrame(type: Int, payload: ByteArray) {
        if (!running || !handshakeDone) return
        queue.offer(frame(type, payload))
    }

    private fun frame(type: Int, payload: ByteArray): ByteArray {
        val len = payload.size + 1
        val buf = ByteArray(5 + payload.size)
        buf[0] = (len ushr 24).toByte()
        buf[1] = (len ushr 16).toByte()
        buf[2] = (len ushr 8).toByte()
        buf[3] = len.toByte()
        buf[4] = type.toByte()
        System.arraycopy(payload, 0, buf, 5, payload.size)
        return buf
    }

    // ------------------------------------------------------------ mensagens

    private fun onReady(payload: ByteArray) {
        val info = JSONObject(String(payload, Charsets.UTF_8))
        val r = Ready(
            max = info.optLong("max", MAX_FILE_SIZE),
            chunk = info.optInt("chunk", CHUNK),
            rate = info.optLong("rate", 0),
            dir = info.optString("dir", "Downloads\\Poltergeist"),
            resume = info.optBoolean("resume", true)
        )
        ready = r
        post { listener?.onReady(r) }
    }

    private fun onOffer(payload: ByteArray) {
        val msg = JSONObject(String(payload, Charsets.UTF_8))
        val offer = Offer(
            id = msg.optInt("id", 0),
            name = safeName(msg.optString("name", "arquivo")),
            size = msg.optLong("size", 0),
            mtime = msg.optLong("mtime", 0),
            batch = msg.optLong("batch", 0),
            index = msg.optInt("index", 0),
            total = msg.optInt("total", 1).coerceAtLeast(1)
        )
        if (offer.id == 0) return
        val lote: List<Offer>
        synchronized(lock) {
            val list = inBatches.getOrPut(offer.batch) { ArrayList() }
            if (list.none { it.id == offer.id }) list.add(offer)
            list.sortBy { it.index }
            if (list.size < offer.total) return
            inBatches.remove(offer.batch)
            lote = list.toList()
            awaiting[offer.batch] = lote
        }
        val batch = offer.batch
        post { listener?.onOffers(batch, "PC", lote) }
    }

    /** Resposta do usuario a um lote oferecido pelo PC (chamar da thread da UI). */
    fun answerBatch(batch: Long, accepted: Boolean) {
        val offers = synchronized(lock) { awaiting.remove(batch) } ?: return
        Thread({ answerBatchNow(offers, accepted) }, "pg-files-answer").apply {
            isDaemon = true
            start()
        }
    }

    private fun answerBatchNow(offers: List<Offer>, accepted: Boolean) {
        for (offer in offers) {
            if (!accepted) {
                sendJson(
                    TYPE_FILE_ACCEPT,
                    JSONObject().put("id", offer.id).put("offset", -1)
                        .put("error", "recusado pelo celular")
                )
                continue
            }
            // A oferta pode ter expirado no PC enquanto o dialogo estava aberto:
            // o FILE_CANCEL ja' chegou e nao adianta abrir um .part orfao.
            val expirou = synchronized(lock) { cancelledOffers.remove(offer.id) }
            if (expirou) {
                post { listener?.onError("${offer.name}: a oferta expirou no PC") }
                continue
            }
            val inc = try {
                prepareIncoming(offer)
            } catch (_: Exception) {
                null
            }
            if (inc == null) {
                sendJson(
                    TYPE_FILE_ACCEPT,
                    JSONObject().put("id", offer.id).put("offset", -1)
                        .put("error", "sem espaco ou erro ao gravar")
                )
                continue
            }
            synchronized(lock) { incoming[offer.id] = inc }
            sendJson(
                TYPE_FILE_ACCEPT,
                JSONObject().put("id", offer.id)
                    .put("offset", inc.received)
                    .put("name", offer.name)
            )
        }
    }

    private fun prepareIncoming(offer: Offer): Incoming? {
        val max = ready?.max ?: MAX_FILE_SIZE
        if (offer.size < 0 || offer.size > max) return null
        val dir = File(context.filesDir, INCOMING_DIR)
        if (!dir.isDirectory && !dir.mkdirs()) return null
        val part = partFile(dir, offer.name, offer.size, offer.mtime)
        var offset = if (part.exists()) part.length() else 0L
        if (offset > offer.size) {
            part.delete()
            offset = 0
        }
        val free = try {
            StatFs(dir.absolutePath).availableBytes
        } catch (_: Exception) {
            0L
        }
        if (free < (offer.size - offset) + MIN_FREE) return null

        val digest = MessageDigest.getInstance("SHA-256")
        if (offset > 0) {
            var left = offset
            part.inputStream().use { ins ->
                val buf = ByteArray(256 * 1024)
                while (left > 0) {
                    val n = ins.read(buf, 0, minOf(buf.size.toLong(), left).toInt())
                    if (n <= 0) break
                    digest.update(buf, 0, n)
                    left -= n
                }
            }
        }
        val stream = FileOutputStream(part, true)
        return Incoming(offer, part, stream, digest, offset, offset)
    }

    private fun onData(payload: ByteArray) {
        if (payload.size < 9) return
        val oid = u32(payload, 0)
        val inc = synchronized(lock) { incoming[oid] } ?: return
        synchronized(inc) {
            if (inc.finished) return
            val dataLen = payload.size - 8
            val room = (inc.offer.size - inc.received)
                .coerceAtMost(dataLen.toLong())
                .toInt()
            if (room <= 0) return
            try {
                inc.stream.write(payload, 8, room)
            } catch (e: IOException) {
                failIncoming(oid, "erro de escrita: ${e.message}")
                return
            }
            inc.digest.update(payload, 8, room)
            inc.received += room
            if (inc.received - inc.lastAck >= ACK_EVERY ||
                inc.received >= inc.offer.size
            ) {
                inc.lastAck = inc.received
                sendJson(
                    TYPE_FILE_ACK,
                    JSONObject().put("id", oid).put("received", inc.received)
                )
            }
            if (inc.received - inc.lastPosted >= 256L * 1024 ||
                inc.received >= inc.offer.size
            ) {
                inc.lastPosted = inc.received
                val done = inc.received
                val total = inc.offer.size
                val name = inc.offer.name
                post { listener?.onProgress(false, name, done, total) }
            }
        }
    }

    private fun failIncoming(oid: Int, motivo: String) {
        val inc = synchronized(lock) { incoming.remove(oid) } ?: return
        synchronized(inc) {
            inc.finished = true
            try {
                inc.stream.flush()
                inc.stream.close()
            } catch (_: IOException) {
            }
        }
        inc.part.delete()
        sendJson(
            TYPE_FILE_RESULT,
            JSONObject().put("id", oid).put("ok", false)
                .put("saved", "").put("error", motivo)
        )
        post { listener?.onError("${inc.offer.name}: $motivo") }
    }

    private fun onEnd(payload: ByteArray) {
        val msg = JSONObject(String(payload, Charsets.UTF_8))
        val oid = msg.optInt("id", -1)
        val expected = msg.optString("sha256", "")
        val inc = synchronized(lock) { incoming.remove(oid) } ?: return

        var error = ""
        synchronized(inc) {
            inc.finished = true
            try {
                inc.stream.flush()
                inc.stream.close()
            } catch (_: IOException) {
            }
            if (inc.received != inc.offer.size) {
                error = "tamanho diferente (${inc.received} de ${inc.offer.size} bytes)"
            } else if (expected.isNotEmpty() &&
                hex(inc.digest.digest()) != expected.lowercase()
            ) {
                error = "SHA-256 nao confere (arquivo corrompido)"
            }
        }

        var saved = ""
        if (error.isEmpty()) {
            saved = try {
                saveToDownloads(inc)
            } catch (e: Exception) {
                error = e.message ?: "nao consegui salvar"
                ""
            }
        }
        inc.part.delete()

        sendJson(
            TYPE_FILE_RESULT,
            JSONObject().put("id", oid)
                .put("ok", error.isEmpty())
                .put("saved", saved)
                .put("error", error)
                .put("sha256", expected)
                .put("size", inc.offer.size)
        )
        if (error.isEmpty()) {
            val name = saved
            val size = inc.offer.size
            post { listener?.onSaved(name, size) }
        } else {
            val name = inc.offer.name
            post { listener?.onError("$name: $error") }
        }
    }

    private fun saveToDownloads(inc: Incoming): String {
        val resolver = context.contentResolver
        val collection = MediaStore.Downloads.getContentUri(MediaStore.VOLUME_EXTERNAL_PRIMARY)
        val relative = Environment.DIRECTORY_DOWNLOADS + "/" + DEST_NAME
        var name = inc.offer.name
        var i = 1
        while (nameExists(resolver, collection, relative, name) && i < 1000) {
            name = numbered(inc.offer.name, i)
            i++
        }
        val values = ContentValues().apply {
            put(MediaStore.Downloads.DISPLAY_NAME, name)
            put(MediaStore.Downloads.MIME_TYPE, mimeOf(name))
            put(MediaStore.Downloads.RELATIVE_PATH, relative)
            put(MediaStore.Downloads.IS_PENDING, 1)
        }
        val uri = resolver.insert(collection, values)
            ?: throw IOException("o sistema recusou salvar em Download/Poltergeist")
        try {
            resolver.openOutputStream(uri)?.use { out ->
                inc.part.inputStream().use { input ->
                    input.copyTo(out, 256 * 1024)
                }
            } ?: throw IOException("sem acesso ao arquivo de destino")
            val done = ContentValues().apply {
                put(MediaStore.Downloads.IS_PENDING, 0)
            }
            resolver.update(uri, done, null, null)
        } catch (e: Exception) {
            try {
                resolver.delete(uri, null, null)
            } catch (_: Exception) {
            }
            throw e
        }
        return name
    }

    private fun nameExists(
        resolver: android.content.ContentResolver,
        collection: Uri,
        relative: String,
        name: String
    ): Boolean {
        val projection = arrayOf(MediaStore.Downloads._ID)
        val selection = "${MediaStore.Downloads.RELATIVE_PATH} LIKE ? AND " +
            "${MediaStore.Downloads.DISPLAY_NAME}=?"
        return try {
            resolver.query(
                collection, projection, selection,
                arrayOf("$relative%", name), null
            )?.use { it.count > 0 } ?: false
        } catch (_: Exception) {
            false
        }
    }

    private fun numbered(name: String, index: Int): String {
        val dot = name.lastIndexOf('.')
        return if (dot > 0) {
            "${name.substring(0, dot)} ($index)${name.substring(dot)}"
        } else {
            "$name ($index)"
        }
    }

    private fun mimeOf(name: String): String {
        val ext = name.substringAfterLast('.', "").lowercase()
        return MimeTypeMap.getSingleton().getMimeTypeFromExtension(ext)
            ?: "application/octet-stream"
    }

    // ------------------------------------------------------------ envio

    /**
     * Oferece arquivos escolhidos no SAF ao PC. A Activity ja confirmou o lote;
     * o PC ainda pergunta ao usuario antes de aceitar.
     */
    fun sendFiles(picked: List<Picked>) {
        if (synchronized(outLock) { sending }) {
            post { listener?.onError("ja' existe um envio em andamento") }
            return
        }
        val max = ready?.max ?: MAX_FILE_SIZE
        val valid = picked.filter { it.size >= 0 && it.size <= max }
        if (valid.isEmpty()) {
            post { listener?.onError("nenhum arquivo valido para enviar") }
            return
        }
        val batch = SecureRandom().nextInt(Int.MAX_VALUE).toLong()
        val ids = valid.map { newId() }
        synchronized(outLock) {
            outFiles = valid
            outIds = ids.toSet()
            outAccepted.clear()
            outAcked.clear()
            outResults.clear()
            outCancelled.clear()
            outPending = valid.size
            sending = true
            outLock.notifyAll()
        }
        val total = valid.size
        for ((i, p) in valid.withIndex()) {
            sendJson(
                TYPE_FILE_OFFER,
                JSONObject().put("id", ids[i])
                    .put("name", p.name)
                    .put("size", p.size)
                    .put("mtime", p.mtime)
                    .put("batch", batch)
                    .put("index", i)
                    .put("total", total)
            )
        }
        sender = Thread({ runOutgoing(ids, valid) }, "pg-files-out").apply {
            isDaemon = true
            start()
        }
    }

    private fun runOutgoing(ids: List<Int>, files: List<Picked>) {
        var ok = true
        var problema: String? = null
        var motivoRecusa: String? = null
        var recusados = 0
        try {
            synchronized(outLock) {
                val deadline = SystemClock.elapsedRealtime() + 130_000
                while (running && outPending > 0) {
                    val left = deadline - SystemClock.elapsedRealtime()
                    if (left <= 0) throw IOException("o PC nao respondeu a oferta")
                    outLock.wait(minOf(left, 500))
                }
                if (!running) return
            }
            for ((i, p) in files.withIndex()) {
                if (!running) return
                val oid = ids[i]
                val offset = synchronized(outLock) { outAccepted[oid] ?: -1L }
                if (offset < 0) {
                    // Rejeitado (ou oferta expirada) no PC. Nao e' sucesso:
                    // guarda o motivo para avisar o usuario no final.
                    ok = false
                    recusados++
                    if (motivoRecusa == null) {
                        motivoRecusa = synchronized(outLock) { outRefused[oid] }
                            ?: "sem resposta do PC"
                    }
                    if (problema == null) {
                        problema = "O PC não aceitou o envio: $motivoRecusa"
                    }
                    continue
                }
                if (synchronized(outLock) { oid in outCancelled }) {
                    ok = false
                    if (problema == null) problema = "o envio foi cancelado"
                    continue
                }
                val erro = sendOne(oid, p, offset)
                if (erro != null) {
                    ok = false
                    if (problema == null) problema = erro
                }
            }
            if (recusados > 1 && motivoRecusa != null) {
                problema = "O PC não aceitou $recusados arquivos: $motivoRecusa"
            }
        } catch (e: Exception) {
            ok = false
            if (running) problema = e.message ?: "envio interrompido"
        } finally {
            synchronized(outLock) {
                sending = false
                outPending = 0
                outIds = emptySet()
                outRefused.clear()
                outLock.notifyAll()
            }
            if (running && !ok) {
                val msg = problema ?: "o envio nao foi concluido"
                post { listener?.onError(msg) }
            }
            post { listener?.onBatchDone(true, ok) }
        }
    }

    private fun sendOne(oid: Int, picked: Picked, offset: Long): String? {
        val size = picked.size
        synchronized(outLock) { outAcked[oid] = offset }
        val digest = MessageDigest.getInstance("SHA-256")
        post { listener?.onProgress(true, picked.name, offset, size) }
        try {
            context.contentResolver.openInputStream(picked.uri)?.use { raw ->
                val input = if (raw is BufferedInputStream) raw
                else BufferedInputStream(raw, 256 * 1024)

                var left = offset
                if (left > 0) {
                    val skip = ByteArray(256 * 1024)
                    while (left > 0) {
                        val n = input.read(skip, 0, minOf(skip.size.toLong(), left).toInt())
                        if (n <= 0) break
                        digest.update(skip, 0, n)
                        left -= n
                    }
                }

                val buf = ByteArray(CHUNK)
                var seq = 0
                var sent = offset
                var lastPosted = sent
                while (running) {
                    waitWindow(oid, sent)
                    val n = input.read(buf)
                    if (n <= 0) break
                    queue.offer(dataFrame(oid, seq, buf, n))
                    digest.update(buf, 0, n)
                    sent += n
                    seq = (seq + 1) and 0x7FFFFFFF
                    if (sent - lastPosted >= 256L * 1024) {
                        lastPosted = sent
                        val done = sent
                        val name = picked.name
                        post { listener?.onProgress(true, name, done, size) }
                    }
                }
                if (!running) return "${picked.name}: envio interrompido"

                val sha = hex(digest.digest())
                sendJson(TYPE_FILE_END, JSONObject().put("id", oid).put("sha256", sha))
                val result = awaitResult(oid)
                val sucesso = result?.optBoolean("ok", false) ?: false
                if (sucesso) {
                    post { listener?.onSent(picked.name, size) }
                    return null
                }
                val erro = result?.optString("error", "").orEmpty()
                    .ifEmpty { "o PC nao confirmou" }
                return "${picked.name}: $erro"
            } ?: return "${picked.name}: sem acesso ao arquivo"
        } catch (e: Exception) {
            return "${picked.name}: ${e.message ?: "envio falhou"}"
        }
    }

    private fun dataFrame(oid: Int, seq: Int, data: ByteArray, len: Int): ByteArray {
        val body = 1 + 8 + len
        val buf = ByteArray(4 + body)
        buf[0] = (body ushr 24).toByte()
        buf[1] = (body ushr 16).toByte()
        buf[2] = (body ushr 8).toByte()
        buf[3] = body.toByte()
        buf[4] = TYPE_FILE_DATA.toByte()
        buf[5] = (oid ushr 24).toByte()
        buf[6] = (oid ushr 16).toByte()
        buf[7] = (oid ushr 8).toByte()
        buf[8] = oid.toByte()
        buf[9] = (seq ushr 24).toByte()
        buf[10] = (seq ushr 16).toByte()
        buf[11] = (seq ushr 8).toByte()
        buf[12] = seq.toByte()
        System.arraycopy(data, 0, buf, 13, len)
        return buf
    }

    private fun waitWindow(oid: Int, sent: Long) {
        synchronized(outLock) {
            val deadline = SystemClock.elapsedRealtime() + 30_000
            while (running) {
                if (oid in outCancelled) throw IOException("cancelado pelo PC")
                val acked = outAcked[oid] ?: 0L
                if (sent - acked <= WINDOW) return
                val left = deadline - SystemClock.elapsedRealtime()
                if (left <= 0) throw IOException("o PC parou de confirmar o recebimento")
                outLock.wait(minOf(left, 500))
            }
            throw IOException("conexao encerrada")
        }
    }

    private fun awaitResult(oid: Int): JSONObject? {
        synchronized(outLock) {
            val deadline = SystemClock.elapsedRealtime() + 60_000
            while (running) {
                outResults[oid]?.let { return it }
                if (oid in outCancelled) {
                    return JSONObject().put("ok", false).put("error", "cancelado")
                }
                val left = deadline - SystemClock.elapsedRealtime()
                if (left <= 0) return null
                outLock.wait(minOf(left, 500))
            }
            return null
        }
    }

    private fun onAccept(payload: ByteArray) {
        val msg = JSONObject(String(payload, Charsets.UTF_8))
        val oid = msg.optInt("id", -1)
        val offset = msg.optLong("offset", -1)
        val isOut = synchronized(outLock) { oid in outIds }
        if (!isOut) {
            // Resposta do PC a uma oferta nossa de recebimento (recusa/expirou).
            if (offset < 0) cleanupIncoming(oid, "o PC recusou o arquivo")
            return
        }
        synchronized(outLock) {
            outAccepted[oid] = offset
            if (offset < 0) {
                // O PC mandou o motivo no proprio ACCEPT (recusa, expiracao,
                // falta de espaco...). Sem guardar, o app dizia "Envio
                // concluido" mesmo sem nada ter sido transferido.
                outRefused[oid] = msg.optString("error", "")
                    .ifBlank { "o PC nao aceitou o envio" }
            }
            if (outPending > 0) outPending--
            outLock.notifyAll()
        }
    }

    private fun cleanupIncoming(oid: Int, motivo: String) {
        val inc = synchronized(lock) { incoming.remove(oid) } ?: return
        synchronized(inc) {
            inc.finished = true
            try {
                inc.stream.flush()
                inc.stream.close()
            } catch (_: IOException) {
            }
        }
        inc.part.delete()
        post { listener?.onError("${inc.offer.name}: $motivo") }
    }

    private fun onAck(payload: ByteArray) {
        val msg = JSONObject(String(payload, Charsets.UTF_8))
        val oid = msg.optInt("id", -1)
        val received = msg.optLong("received", 0)
        synchronized(outLock) {
            val atual = outAcked[oid] ?: 0L
            if (received > atual) outAcked[oid] = received
            outLock.notifyAll()
        }
    }

    private fun onResult(payload: ByteArray) {
        val msg = JSONObject(String(payload, Charsets.UTF_8))
        val oid = msg.optInt("id", -1)
        synchronized(outLock) {
            outResults[oid] = msg
            outLock.notifyAll()
        }
    }

    private fun onCancel(payload: ByteArray) {
        val msg = JSONObject(String(payload, Charsets.UTF_8))
        val oid = msg.optInt("id", -1)
        synchronized(outLock) {
            outCancelled.add(oid)
            outLock.notifyAll()
        }
        val inc = synchronized(lock) {
            cancelledOffers.add(oid)
            incoming.remove(oid)
        }
        if (inc != null) {
            synchronized(inc) {
                inc.finished = true
                try {
                    inc.stream.flush()
                    inc.stream.close()
                } catch (_: IOException) {
                }
            }
            inc.part.delete()
            post { listener?.onError("${inc.offer.name}: cancelado pelo PC") }
        }
    }

    // ------------------------------------------------------------ util

    private fun post(block: () -> Unit) {
        main.post(block)
    }

    private fun newId(): Int {
        val rnd = SecureRandom()
        while (true) {
            val id = rnd.nextInt(Int.MAX_VALUE)
            if (id != 0 && synchronized(outLock) { id !in outIds }) return id
        }
    }

    private fun partFile(dir: File, name: String, size: Long, mtime: Long): File {
        val raw = LocalCrypto.sha256(name.toByteArray(Charsets.UTF_8))
        val key = raw.take(8).joinToString("") { "%02x".format(it.toInt() and 0xFF) }
        return File(dir, ".poltergeist-$key-$size-$mtime.part")
    }

    private fun cleanupParts() {
        val dir = File(context.filesDir, INCOMING_DIR)
        if (!dir.isDirectory) return
        val limit = System.currentTimeMillis() - 7L * 24 * 3600 * 1000
        dir.listFiles()?.forEach { file ->
            if (file.name.startsWith(".poltergeist-") &&
                file.name.endsWith(".part") &&
                file.lastModified() < limit
            ) {
                file.delete()
            }
        }
    }

    private fun describe(e: Exception): String = when (e) {
        is java.io.EOFException -> "canal de arquivos encerrado pelo PC"
        is java.net.SocketTimeoutException -> "canal de arquivos: o PC nao respondeu"
        is java.net.ConnectException -> "canal de arquivos: conexao recusada"
        is java.net.UnknownHostException -> "canal de arquivos: endereco invalido"
        is java.net.SocketException -> "canal de arquivos: conexao interrompida"
        is javax.net.ssl.SSLException -> "canal de arquivos: falha no TLS"
        else -> e.message ?: e.javaClass.simpleName
    }

    companion object {
        const val TYPE_FILE_READY = 0x19
        const val TYPE_FILE_OFFER = 0x20
        const val TYPE_FILE_ACCEPT = 0x21
        const val TYPE_FILE_DATA = 0x22
        const val TYPE_FILE_ACK = 0x23
        const val TYPE_FILE_END = 0x24
        const val TYPE_FILE_RESULT = 0x25
        const val TYPE_FILE_CANCEL = 0x26

        private const val TYPE_HELLO = 0x10
        private const val TYPE_CHALLENGE = 0x15
        private const val TYPE_INFO = 0x12

        private const val CHUNK = 64 * 1024
        private const val WINDOW = 2 * 1024 * 1024
        private const val ACK_EVERY = 512 * 1024
        private const val MAX_FILE_SIZE = 4L * 1024 * 1024 * 1024
        private const val MIN_FREE = 512L * 1024 * 1024
        private const val MAX_INCOMING = 1 shl 20

        private const val INCOMING_DIR = "incoming"
        const val DEST_NAME = "Poltergeist"

        private fun u32(bytes: ByteArray, off: Int): Int =
            ((bytes[off].toInt() and 0xFF) shl 24) or
                ((bytes[off + 1].toInt() and 0xFF) shl 16) or
                ((bytes[off + 2].toInt() and 0xFF) shl 8) or
                (bytes[off + 3].toInt() and 0xFF)

        private fun hex(bytes: ByteArray): String {
            val sb = StringBuilder(bytes.size * 2)
            for (b in bytes) sb.append("%02x".format(b.toInt() and 0xFF))
            return sb.toString()
        }

        /** Nome seguro para o MediaStore (sem caminhos nem caracteres proibidos). */
        fun safeName(raw: String): String {
            val base = raw.replace('\\', '/').substringAfterLast('/')
            val limpo = base.filter { it.code >= 32 && it !in "<>:\"/\\|?*" }
                .trim()
                .trimEnd('.', ' ')
            return limpo.ifEmpty { "arquivo" }.take(120)
        }

        /** Le nome, tamanho e data de uma URI do SAF (null se nao der para saber o tamanho). */
        fun describe(context: Context, uri: Uri): Picked? {
            var name = uri.lastPathSegment?.substringAfterLast('/') ?: "arquivo"
            var size = -1L
            var mtime = 0L
            try {
                context.contentResolver.query(uri, null, null, null, null)?.use { c ->
                    if (c.moveToFirst()) {
                        val nameIdx = c.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                        if (nameIdx >= 0 && !c.isNull(nameIdx)) {
                            name = c.getString(nameIdx) ?: name
                        }
                        val sizeIdx = c.getColumnIndex(OpenableColumns.SIZE)
                        if (sizeIdx >= 0 && !c.isNull(sizeIdx)) size = c.getLong(sizeIdx)
                        val mtIdx = c.getColumnIndex(
                            DocumentsContract.Document.COLUMN_LAST_MODIFIED
                        )
                        if (mtIdx >= 0 && !c.isNull(mtIdx)) mtime = c.getLong(mtIdx) / 1000
                    }
                }
            } catch (_: Exception) {
            }
            if (size < 0) {
                try {
                    context.contentResolver.openAssetFileDescriptor(uri, "r")?.use { fd ->
                        if (fd.length >= 0) size = fd.length
                    }
                } catch (_: Exception) {
                }
            }
            if (size < 0) return null
            return Picked(uri, safeName(name), size, mtime)
        }

        fun describeAll(context: Context, uris: List<Uri>): List<Picked> =
            uris.mapNotNull { describe(context, it) }
    }
}
