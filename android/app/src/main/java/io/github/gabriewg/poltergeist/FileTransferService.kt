// SPDX-License-Identifier: AGPL-3.0-or-later
package io.github.gabriewg.poltergeist

import android.app.DownloadManager
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.IBinder
import android.os.SystemClock

/**
 * Foreground service que mantem o processo vivo durante uma transferencia.
 *
 * O canal de arquivos em si vive no [FileClient] da Activity: este servico so'
 * segura a notificacao de progresso (e impede o Android de matar o app no meio
 * de um envio/recebimento). Ele tambem publica a notificacao "Salvo em
 * Download/Poltergeist" com o atalho para abrir a pasta.
 */
class FileTransferService : Service() {

    companion object {
        private const val CHANNEL = "poltergeist_files"
        private const val ONGOING_ID = 41
        private const val SAVED_ID = 42

        @Volatile
        private var instance: FileTransferService? = null

        fun start(context: Context, text: String) {
            val intent = Intent(context, FileTransferService::class.java)
                .putExtra("text", text)
            context.startForegroundService(intent)
        }

        /** Atualiza a notificacao de progresso (chamar da thread principal). */
        fun update(text: String) {
            instance?.publish(text)
        }

        fun stop(context: Context) {
            context.stopService(Intent(context, FileTransferService::class.java))
        }

        /** Notificacao de arquivo recebido, com atalho para a pasta Downloads. */
        fun notifySaved(context: Context, name: String, count: Int = 1) {
            val nm = context.getSystemService(NotificationManager::class.java) ?: return
            ensureChannel(context, nm)
            val titulo = if (count > 1) "$count arquivos recebidos" else "Arquivo recebido"
            val texto = if (count > 1) "Último: $name em Download/Poltergeist"
            else "$name em Download/Poltergeist"
            val notif = Notification.Builder(context, CHANNEL)
                .setSmallIcon(android.R.drawable.stat_sys_download_done)
                .setContentTitle(titulo)
                .setContentText(texto)
                .setAutoCancel(true)
                .setContentIntent(openDownloads(context))
                .build()
            try {
                nm.notify(SAVED_ID, notif)
            } catch (_: SecurityException) {
            }
        }

        private fun ensureChannel(context: Context, nm: NotificationManager) {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O &&
                nm.getNotificationChannel(CHANNEL) == null
            ) {
                nm.createNotificationChannel(
                    NotificationChannel(
                        CHANNEL,
                        "Transferência de arquivos",
                        NotificationManager.IMPORTANCE_LOW
                    )
                )
            }
        }

        private fun openDownloads(context: Context): PendingIntent {
            val intent = Intent(DownloadManager.ACTION_VIEW_DOWNLOADS)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            return PendingIntent.getActivity(
                context, 0, intent,
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
            )
        }
    }

    private var lastText = "Transferindo arquivos…"
    // A barra da Activity atualiza varias vezes por segundo; a notificacao
    // nao precisa (e o Android passa a descartar/limitar atualizacoes).
    private var lastPublishedAt = 0L
    private var lastPublishedText: String? = null

    override fun onCreate() {
        super.onCreate()
        instance = this
        val nm = getSystemService(NotificationManager::class.java)
        if (nm != null) ensureChannel(this, nm)
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        intent?.getStringExtra("text")?.let { lastText = it }
        startForeground(ONGOING_ID, build(lastText))
        return START_NOT_STICKY
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onDestroy() {
        if (instance === this) instance = null
        super.onDestroy()
    }

    private fun publish(text: String) {
        lastText = text
        if (text == lastPublishedText) return
        val now = SystemClock.elapsedRealtime()
        if (now - lastPublishedAt < 1000L) return
        lastPublishedAt = now
        lastPublishedText = text
        val nm = getSystemService(NotificationManager::class.java) ?: return
        try {
            nm.notify(ONGOING_ID, build(text))
        } catch (_: SecurityException) {
        }
    }

    private fun build(text: String): Notification {
        return Notification.Builder(this, CHANNEL)
            .setSmallIcon(android.R.drawable.stat_sys_download)
            .setContentTitle("Poltergeist")
            .setContentText(text)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setContentIntent(openDownloads(this))
            .build()
    }
}
