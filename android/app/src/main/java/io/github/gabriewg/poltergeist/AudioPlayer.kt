// SPDX-License-Identifier: AGPL-3.0-or-later
package io.github.gabriewg.poltergeist

import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioTrack
import android.media.MediaCodec
import android.media.MediaFormat
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit

/**
 * Toca o audio do PC (Opus) no aparelho.
 *
 * O servidor manda pacotes Opus de 20 ms; o MediaCodec decodifica para PCM
 * 16-bit e o AudioTrack toca em streaming. A fila e' curta de proposito: se o
 * aparelho nao acompanhar (ou a tela pausar), o audio velho e' descartado em
 * vez de acumular atraso.
 */
class AudioPlayer(
    private val sampleRate: Int,
    private val channels: Int,
    private val onError: (String) -> Unit
) {
    private val queue = LinkedBlockingQueue<ByteArray>(MAX_PACKETS)
    @Volatile
    private var running = true
    private var thread: Thread? = null

    fun start() {
        thread = Thread({ loop() }, "pg-audio").apply {
            isDaemon = true
            start()
        }
    }

    /** Recebe um pacote Opus do servidor (chamado na thread de rede). */
    fun feed(packet: ByteArray) {
        if (!running || packet.isEmpty()) return
        if (!queue.offer(packet)) {
            // Fila cheia: joga o mais antigo fora para nao atrasar o som.
            queue.poll()
            queue.offer(packet)
        }
    }

    fun stop() {
        running = false
        queue.clear()
        val t = thread
        thread = null
        t?.interrupt()
        if (t != null && t !== Thread.currentThread()) {
            try {
                t.join(1000)
            } catch (_: InterruptedException) {
                Thread.currentThread().interrupt()
            }
        }
    }

    private fun loop() {
        var codec: MediaCodec? = null
        var track: AudioTrack? = null
        try {
            codec = MediaCodec.createDecoderByType(MediaFormat.MIMETYPE_AUDIO_OPUS)
            val format = MediaFormat.createAudioFormat(
                MediaFormat.MIMETYPE_AUDIO_OPUS, sampleRate, channels
            )
            format.setByteBuffer("csd-0", ByteBuffer.wrap(opusHead(channels)))
            // O decodificador Opus do Android espera tres buffers de configuracao
            // (csd-0/1/2) antes dos pacotes: cabeçalho, atraso do codec e
            // pre-roll de busca. Sem csd-1/csd-2 o MediaCodec enfileira os
            // primeiros pacotes de audio nesses lugares, interpreta os bytes
            // como nanossegundos e descarta todas as amostras: silencio.
            format.setByteBuffer("csd-1", le64(CODEC_DELAY_NS))
            format.setByteBuffer("csd-2", le64(SEEK_PREROLL_NS))
            format.setInteger(MediaFormat.KEY_PCM_ENCODING, AudioFormat.ENCODING_PCM_16BIT)
            codec.configure(format, null, null, 0)
            codec.start()

            track = createTrack()
            // Comeca com o buffer praticamente cheio: tocar com ele vazio gera
            // estalos no comeco enquanto o decodificador aquece. 9 pacotes de
            // 20 ms = 180 ms, o mesmo tamanho da folga do AudioTrack.
            val inicioEnvio = System.nanoTime() + 300_000_000L
            while (running && queue.size < 9 && System.nanoTime() < inicioEnvio) {
                Thread.sleep(10)
            }
            track.play()

            val info = MediaCodec.BufferInfo()
            var pts = 0L
            while (running) {
                val packet = queue.poll(20, TimeUnit.MILLISECONDS)
                if (packet != null) {
                    var offset = 0
                    while (offset < packet.size && running) {
                        val index = codec.dequeueInputBuffer(5_000)
                        if (index < 0) break
                        val buffer = codec.getInputBuffer(index) ?: break
                        buffer.clear()
                        val n = minOf(buffer.remaining(), packet.size - offset)
                        buffer.put(packet, offset, n)
                        codec.queueInputBuffer(index, 0, n, pts, 0)
                        offset += n
                        pts += FRAME_US
                    }
                }
                drain(codec, track, info)
            }
        } catch (e: Exception) {
            if (running) onError(e.message ?: "falha ao tocar o audio")
        } finally {
            running = false
            try {
                codec?.stop()
            } catch (_: Exception) {
            }
            try {
                codec?.release()
            } catch (_: Exception) {
            }
            try {
                track?.pause()
                track?.flush()
                track?.release()
            } catch (_: Exception) {
            }
        }
    }

    private fun drain(
        codec: MediaCodec,
        track: AudioTrack,
        info: MediaCodec.BufferInfo
    ) {
        while (true) {
            val index = codec.dequeueOutputBuffer(info, 0)
            if (index < 0) return
            val buffer: ByteBuffer? = codec.getOutputBuffer(index)
            if (buffer != null && info.size > 0) {
                val pcm = ByteArray(info.size)
                buffer.position(info.offset)
                buffer.get(pcm, 0, info.size)
                val escritos = track.write(pcm, 0, pcm.size, AudioTrack.WRITE_BLOCKING)
                if (escritos < 0) {
                    throw IllegalStateException("AudioTrack recusou o audio ($escritos)")
                }
            }
            codec.releaseOutputBuffer(index, false)
        }
    }

    private fun createTrack(): AudioTrack {
        val canal = if (channels == 1)
            AudioFormat.CHANNEL_OUT_MONO
        else
            AudioFormat.CHANNEL_OUT_STEREO
        val atributos = AudioAttributes.Builder()
            .setUsage(AudioAttributes.USAGE_MEDIA)
            .setContentType(AudioAttributes.CONTENT_TYPE_MOVIE)
            .build()
        val formato = AudioFormat.Builder()
            .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
            .setSampleRate(sampleRate)
            .setChannelMask(canal)
            .build()
        val minimo = AudioTrack.getMinBufferSize(
            sampleRate, canal, AudioFormat.ENCODING_PCM_16BIT
        )
        // ~160 ms de folga: absorve o jitter do Wi-Fi sem aumentar demais o
        // atraso. Com 100 ms o buffer esvaziava e o AudioTrack estalava.
        val buffer = maxOf(minimo, sampleRate * 160 / 1000 * channels * 2)
        return AudioTrack(
            atributos,
            formato,
            buffer,
            AudioTrack.MODE_STREAM,
            AudioManager.AUDIO_SESSION_ID_GENERATE
        )
    }

    companion object {
        // 1 s de audio: mais que isso so' aumentaria o atraso percebido.
        private const val MAX_PACKETS = 50
        private const val FRAME_US = 20_000L

        // 312 amostras a 48 kHz: o pre-skip do OpusHead que montamos abaixo.
        private const val CODEC_DELAY_NS = 6_500_000L
        // 80 ms, o valor fixo do RFC 7845 para pre-roll de busca.
        private const val SEEK_PREROLL_NS = 80_000_000L

        /** Inteiro de 64 bits que o MediaCodec espera em csd-1/csd-2 (ns). */
        private fun le64(value: Long): ByteBuffer {
            val bytes = ByteBuffer.allocate(8).order(ByteOrder.LITTLE_ENDIAN)
            bytes.putLong(value)
            bytes.flip()
            return bytes
        }

        /** Cabecalho OpusHead minimo exigido pelo MediaCodec (RFC 7845). */
        private fun opusHead(channels: Int): ByteArray {
            val head = ByteBuffer.allocate(19).order(ByteOrder.LITTLE_ENDIAN)
            head.put("OpusHead".toByteArray(Charsets.US_ASCII))
            head.put(1)                       // versao
            head.put(channels.toByte())       // canais
            head.putShort(312)                // pre-skip
            head.putInt(48_000)               // taxa de entrada
            head.putShort(0)                  // ganho de saida
            head.put(0)                       // familia de mapeamento
            return head.array()
        }
    }
}
