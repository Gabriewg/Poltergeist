// SPDX-License-Identifier: AGPL-3.0-or-later
package io.github.gabriewg.poltergeist

import android.graphics.SurfaceTexture
import android.media.MediaCodec
import android.media.MediaFormat
import android.os.Build
import android.os.Process
import android.view.Surface
import java.nio.ByteBuffer
import java.util.ArrayDeque

/**
 * Decodifica H.264 (Annex-B) direto em um `Surface` (o `TextureView`).
 *
 * O servidor manda SPS/PPS em VIDEO_CONFIG e um access unit por VIDEO_H264.
 * O decoder roda em uma thread propria: a thread de rede so enfileira os
 * pacotes, sem bloquear a leitura do socket.
 *
 * Recuperacao: se a fila encher (aparelho lento) ou o decoder perder uma
 * referencia, ele descarta o que sobrou, pede um keyframe ao PC (`{"t":"key"}`)
 * e ignora os P-frames ate' o proximo IDR. Nunca se entrega um P-frame solto.
 */
class H264Decoder(
    private val surfaceTexture: SurfaceTexture,
    private val onNeedKeyframe: () -> Unit,
    private val onOutputSize: ((Int, Int) -> Unit)? = null
) {

    companion object {
        private const val MIME = "video/avc"
        private const val MAX_QUEUE = 6

        /** Ha decoder H.264 neste aparelho? (praticamente todo Android 10+) */
        fun isSupported(): Boolean = try {
            val codec = MediaCodec.createDecoderByType(MIME)
            codec.release()
            true
        } catch (_: Exception) {
            false
        }

        /** SPS/PPS (sem start code) a partir de um bloco Annex-B. */
        fun splitCsd(data: ByteArray): Pair<ByteArray?, ByteArray?> {
            var sps: ByteArray? = null
            var pps: ByteArray? = null
            var i = 0
            var inicio = -1
            while (i + 3 < data.size) {
                val start = data[i] == 0.toByte() && data[i + 1] == 0.toByte() &&
                    (data[i + 2] == 1.toByte() ||
                        (data[i + 2] == 0.toByte() && i + 3 < data.size && data[i + 3] == 1.toByte()))
                if (start) {
                    if (inicio >= 0) {
                        val nal = data.copyOfRange(inicio, i)
                        when (nal.getOrNull(0)?.toInt()?.and(0x1F)) {
                            7 -> if (sps == null) sps = nal
                            8 -> if (pps == null) pps = nal
                        }
                    }
                    i += if (data[i + 2] == 1.toByte()) 3 else 4
                    inicio = i
                    continue
                }
                i++
            }
            if (inicio in 0 until data.size) {
                val nal = data.copyOfRange(inicio, data.size)
                when (nal.getOrNull(0)?.toInt()?.and(0x1F)) {
                    7 -> if (sps == null) sps = nal
                    8 -> if (pps == null) pps = nal
                }
            }
            return sps to pps
        }
    }

    private val lock = Object()
    private val queue = ArrayDeque<ByteArray>()
    private var codec: MediaCodec? = null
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

    /** (Re)cria o decoder. `csd` e' o SPS+PPS em Annex-B vindo do servidor. */
    @Synchronized
    fun configure(width: Int, height: Int, csd: ByteArray) {
        stop()
        val (sps, pps) = splitCsd(csd)
        val fmt = MediaFormat.createVideoFormat(MIME, width.coerceAtLeast(16), height.coerceAtLeast(16))
        if (sps != null) fmt.setByteBuffer("csd-0", ByteBuffer.wrap(sps))
        if (pps != null) fmt.setByteBuffer("csd-1", ByteBuffer.wrap(pps))
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            try {
                fmt.setInteger(MediaFormat.KEY_LOW_LATENCY, 1)
            } catch (_: Exception) {
                // alguns decoders recusam a chave; segue no modo normal
            }
        }

        val novoSurface = Surface(surfaceTexture)
        val novoCodec = try {
            MediaCodec.createDecoderByType(MIME).apply {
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
            codec = novoCodec
            surface = novoSurface
            queue.clear()
            resync = true
            pts = 0L
            running = true
        }
        worker = Thread({ loop(novoCodec) }, "h264-decode").apply {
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
                // Perdeu o fio: recomeca do proximo IDR.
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
            c = codec
            s = surface
            codec = null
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
                if (!running || codec !== c) return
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
