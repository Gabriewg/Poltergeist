// SPDX-License-Identifier: AGPL-3.0-or-later
package io.github.gabriewg.poltergeist

import android.graphics.SurfaceTexture
import android.media.MediaCodec
import android.media.MediaFormat
import android.os.Build
import android.os.Process
import android.view.Surface
import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.util.ArrayDeque

/**
 * Decodifica H.264 ou HEVC (Annex-B) direto em um `Surface` (o `TextureView`).
 *
 * O servidor manda o CSD em VIDEO_CONFIG (H.264: SPS/PPS; HEVC: VPS+SPS+PPS) e
 * um access unit por VIDEO_H264. O decoder roda em uma thread propria: a
 * thread de rede so enfileira os pacotes, sem bloquear a leitura do socket.
 *
 * Recuperacao: se a fila encher (aparelho lento) ou o decoder perder uma
 * referencia, ele descarta o que sobrou, pede um keyframe ao PC (`{"t":"key"}`)
 * e ignora os P-frames ate' o proximo IDR/IRAP. Nunca se entrega um P-frame
 * solto.
 */
class VideoDecoder(
    private val surfaceTexture: SurfaceTexture,
    private val onNeedKeyframe: () -> Unit,
    private val onOutputSize: ((Int, Int) -> Unit)? = null
) {

    companion object {
        const val CODEC_H264 = "h264"
        const val CODEC_HEVC = "hevc"
        private const val MAX_QUEUE = 6
        private val START_CODE = byteArrayOf(0, 0, 0, 1)

        fun mimeFor(codec: String): String =
            if (codec == CODEC_HEVC) "video/hevc" else "video/avc"

        /** Ha decoder para este codec neste aparelho? */
        fun isSupported(codec: String = CODEC_H264): Boolean = try {
            val codecObj = MediaCodec.createDecoderByType(mimeFor(codec))
            codecObj.release()
            true
        } catch (_: Exception) {
            false
        }

        private fun h264Type(nal: ByteArray): Int =
            if (nal.isEmpty()) -1 else nal[0].toInt() and 0x1F

        private fun hevcType(nal: ByteArray): Int =
            if (nal.size < 2) -1 else ((nal[0].toInt() and 0xFF) shr 1) and 0x3F

        /** Divide um bloco Annex-B em NALs (sem os bytes de start code). */
        private fun annexbNals(data: ByteArray): List<ByteArray> {
            val out = ArrayList<ByteArray>()
            var i = 0
            var inicio = -1
            while (i + 3 < data.size) {
                val start = data[i] == 0.toByte() && data[i + 1] == 0.toByte() &&
                    (data[i + 2] == 1.toByte() ||
                        (data[i + 2] == 0.toByte() && data[i + 3] == 1.toByte()))
                if (start) {
                    if (inicio >= 0 && i > inicio) {
                        out.add(data.copyOfRange(inicio, i))
                    }
                    i += if (data[i + 2] == 1.toByte()) 3 else 4
                    inicio = i
                    continue
                }
                i++
            }
            if (inicio in 0 until data.size) {
                out.add(data.copyOfRange(inicio, data.size))
            }
            return out.filter { it.isNotEmpty() }
        }

        /**
         * Monta os buffers `csd-N` esperados pelo MediaCodec.
         *
         * H.264: csd-0 = SPS, csd-1 = PPS (como antes). HEVC: o Android pede
         * VPS+SPS+PPS juntos, cada um com start code, em csd-0.
         */
        fun csdParts(data: ByteArray, codec: String): List<ByteArray> {
            val nals = annexbNals(data)
            if (codec == CODEC_HEVC) {
                val vps = nals.firstOrNull { hevcType(it) == 32 }
                val sps = nals.firstOrNull { hevcType(it) == 33 }
                val pps = nals.firstOrNull { hevcType(it) == 34 }
                if (vps == null || sps == null || pps == null) return emptyList()
                val out = ByteArrayOutputStream()
                for (nal in listOf(vps, sps, pps)) {
                    out.write(START_CODE)
                    out.write(nal)
                }
                return listOf(out.toByteArray())
            }
            val sps = nals.firstOrNull { h264Type(it) == 7 }
            val pps = nals.firstOrNull { h264Type(it) == 8 }
            if (sps == null || pps == null) return emptyList()
            return listOf(sps, pps)
        }
    }

    private val lock = Object()
    private val queue = ArrayDeque<ByteArray>()
    private var mediaCodec: MediaCodec? = null
    private var surface: Surface? = null
    private var worker: Thread? = null
    private var running = false
    private var resync = true
    private var pts = 0L

    @Volatile
    var outputWidth = 0
        private set

    @Volatile
    var outputHeight = 0
        private set

    val isRunning: Boolean
        get() = synchronized(lock) { running }

    /**
     * (Re)cria o decoder. `csd` e' o Annex-B vindo do servidor e `codec` diz
     * qual MIME usar ("h264" ou "hevc").
     */
    @Synchronized
    fun configure(width: Int, height: Int, csd: ByteArray, codec: String = CODEC_H264) {
        val codecNorm = if (codec == CODEC_HEVC) CODEC_HEVC else CODEC_H264
        val mime = mimeFor(codecNorm)
        stop()
        val parts = csdParts(csd, codecNorm)
        if (parts.isEmpty()) {
            throw IllegalArgumentException("CSD invalido para $codecNorm")
        }
        val fmt = MediaFormat.createVideoFormat(
            mime,
            width.coerceAtLeast(16),
            height.coerceAtLeast(16)
        )
        parts.forEachIndexed { index, part ->
            fmt.setByteBuffer("csd-$index", ByteBuffer.wrap(part))
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            try {
                fmt.setInteger(MediaFormat.KEY_LOW_LATENCY, 1)
            } catch (_: Exception) {
                // alguns decoders recusam a chave; segue no modo normal
            }
        }

        val novoSurface = Surface(surfaceTexture)
        val novoCodec = try {
            MediaCodec.createDecoderByType(mime).apply {
                configure(fmt, novoSurface, null, 0)
                start()
            }
        } catch (exc: Exception) {
            try {
                novoSurface.release()
            } catch (_: Exception) {
            }
            throw exc
        }

        outputWidth = width
        outputHeight = height
        synchronized(lock) {
            mediaCodec = novoCodec
            surface = novoSurface
            queue.clear()
            resync = true
            pts = 0L
            running = true
        }
        worker = Thread({ loop(novoCodec) }, "video-decode").apply {
            isDaemon = true
            start()
        }
    }

    /** Enfileira um access unit. Chamado da thread de rede. */
    fun enqueue(data: ByteArray, keyframe: Boolean) {
        var pedirKeyframe = false
        synchronized(lock) {
            if (!running) return
            if (resync) {
                if (!keyframe) return
                resync = false
            }
            if (queue.size >= MAX_QUEUE) {
                // Perdeu o fio: recomeca do proximo IDR/IRAP.
                queue.clear()
                resync = true
                pedirKeyframe = true
                if (!keyframe) {
                    // fora do lock abaixo; nao retorna antes para nao perder o pedido
                } else {
                    resync = false
                    queue.addLast(data)
                }
            } else {
                queue.addLast(data)
            }
        }
        if (pedirKeyframe) onNeedKeyframe()
    }

    @Synchronized
    fun stop() {
        val c: MediaCodec?
        val s: Surface?
        synchronized(lock) {
            running = false
            queue.clear()
            resync = true
            c = mediaCodec
            s = surface
            mediaCodec = null
            surface = null
        }
        val t = worker
        worker = null
        if (t != null && t !== Thread.currentThread()) {
            try {
                t.join(600)
            } catch (_: InterruptedException) {
            }
        }
        if (c != null) {
            try {
                c.stop()
            } catch (_: Exception) {
            }
            try {
                c.release()
            } catch (_: Exception) {
            }
        }
        if (s != null) {
            try {
                s.release()
            } catch (_: Exception) {
            }
        }
    }

    private fun loop(c: MediaCodec) {
        try {
            Process.setThreadPriority(Process.THREAD_PRIORITY_DISPLAY)
        } catch (_: Exception) {
        }
        val info = MediaCodec.BufferInfo()
        while (true) {
            synchronized(lock) {
                if (!running || mediaCodec !== c) return
            }
            var trabalhou = false

            // 1) entrega o que ja foi decodificado (renderiza no Surface)
            while (true) {
                val index = try {
                    c.dequeueOutputBuffer(info, 0)
                } catch (_: Exception) {
                    break
                }
                if (index >= 0) {
                    try {
                        c.releaseOutputBuffer(index, true)
                    } catch (_: Exception) {
                        return
                    }
                    trabalhou = true
                } else if (index == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED) {
                    try {
                        val f = c.outputFormat
                        var w = f.getInteger(MediaFormat.KEY_WIDTH)
                        var h = f.getInteger(MediaFormat.KEY_HEIGHT)
                        // Alguns decoders entregam um buffer alinhado maior que o
                        // video visivel; o recorte diz o tamanho real na Surface.
                        // Atencao: crop-* do Android e' INCLUSIVO (ultimo indice
                        // valido), por isso o +1. Sem ele, crop-right=1279 daria
                        // largura 1 e a matriz esticaria 1 pixel na tela toda.
                        try {
                            val cl = if (f.containsKey("crop-left")) f.getInteger("crop-left") else 0
                            val cr = if (f.containsKey("crop-right")) f.getInteger("crop-right") else 0
                            val ct = if (f.containsKey("crop-top")) f.getInteger("crop-top") else 0
                            val cb = if (f.containsKey("crop-bottom")) f.getInteger("crop-bottom") else 0
                            val cw = cr - cl + 1
                            val ch = cb - ct + 1
                            if (cw > 0 && ch > 0) {
                                w = cw
                                h = ch
                            }
                        } catch (_: Exception) {
                        }
                        if (w != outputWidth || h != outputHeight) {
                            outputWidth = w
                            outputHeight = h
                            // A matriz do TextureView precisa casar com o buffer
                            // que esta' de fato na Surface; avisar a UI evita o
                            // "zoom" quando o preset muda de resolucao.
                            onOutputSize?.invoke(w, h)
                        }
                    } catch (_: Exception) {
                    }
                    trabalhou = true
                } else {
                    break
                }
            }

            // 2) alimenta um access unit
            val temDados = synchronized(lock) { queue.isNotEmpty() }
            if (temDados) {
                val inIndex = try {
                    c.dequeueInputBuffer(2_000)
                } catch (_: Exception) {
                    -1
                }
                if (inIndex >= 0) {
                    val item = synchronized(lock) { queue.pollFirst() }
                    if (item != null) {
                        try {
                            val buf = c.getInputBuffer(inIndex)
                            if (buf != null) {
                                buf.clear()
                                buf.put(item)
                                c.queueInputBuffer(inIndex, 0, item.size, pts++, 0)
                                trabalhou = true
                            }
                        } catch (_: Exception) {
                            return
                        }
                    }
                }
            }

            if (!trabalhou) {
                try {
                    Thread.sleep(1)
                } catch (_: InterruptedException) {
                    return
                }
            }
        }
    }
}
