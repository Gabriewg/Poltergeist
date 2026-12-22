// SPDX-License-Identifier: AGPL-3.0-or-later
package io.github.gabriewg.poltergeist

import android.Manifest
import android.animation.Animator
import android.animation.AnimatorListenerAdapter
import android.animation.ValueAnimator
import android.annotation.SuppressLint
import android.app.AlertDialog
import android.app.Dialog
import android.app.DownloadManager
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.PictureInPictureParams
import android.content.ClipData
import android.content.ClipDescription
import android.content.ClipboardManager
import android.content.Intent
import android.content.SharedPreferences
import android.content.pm.ActivityInfo
import android.content.pm.PackageManager
import android.content.res.Configuration
import android.graphics.Bitmap
import android.graphics.Color
import android.graphics.Matrix
import android.graphics.Rect
import android.graphics.SurfaceTexture
import android.graphics.Typeface
import android.graphics.drawable.ColorDrawable
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.os.VibrationEffect
import android.os.Vibrator
import android.os.VibratorManager
import android.text.Editable
import android.text.InputType
import android.text.TextUtils
import android.text.TextWatcher
import android.util.Rational
import android.view.Gravity
import android.view.MotionEvent
import android.view.TextureView
import android.view.View
import android.view.ViewGroup
import android.view.Window
import android.view.WindowManager
import android.view.inputmethod.InputMethodManager
import android.view.animation.AnimationUtils
import android.view.animation.DecelerateInterpolator
import android.widget.CheckBox
import android.widget.EditText
import android.widget.HorizontalScrollView
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.ScrollView
import android.widget.Switch
import android.widget.FrameLayout
import android.widget.TextView
import androidx.biometric.BiometricManager
import androidx.biometric.BiometricPrompt
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.fragment.app.FragmentActivity
import com.google.zxing.integration.android.IntentIntegrator
import org.json.JSONArray
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.util.Locale

class MainActivity : FragmentActivity(), RemoteView.Listener {

    private companion object {
        // Aviso de atualizacao: so' le a API publica e abre o GitHub no
        // navegador. O app NUNCA baixa nem instala nada sozinho.
        const val RELEASES_API =
            "https://api.github.com/repos/Gabriewg/Poltergeist/releases/latest"
        const val RELEASES_URL =
            "https://github.com/Gabriewg/Poltergeist/releases/latest"
        const val UPDATE_CHECK_MS = 24L * 60 * 60 * 1000
        // Alerta de UAC: canal proprio e id fixo para poder cancelar quando o
        // pedido termina.
        const val UAC_CHANNEL = "uac"
        const val UAC_NOTIFICATION_ID = 7
        // Aprovar exige segurar o dedo: um toque acidental nunca eleva o PC.
        const val UAC_HOLD_MS = 1000L
        // Se o PC nao responder em 9 s, o cartao volta a aceitar decisao.
        const val UAC_RESULT_TIMEOUT_MS = 9000L
        // "Ver tela" do UAC no modo so' touchpad: se o espelho nao responder,
        // explica que Aprovar fica bloqueado.
        const val UAC_VIEW_TIMEOUT_MS = 6000L
        // Confirmacao do modo so' touchpad (servidor novo responde no SCREEN).
        const val TOUCHPAD_ENTER_TIMEOUT_MS = 3000L
        // Volta do video ao sair do modo (se o SCREEN nao chegar, libera o menu).
        const val TOUCHPAD_EXIT_TIMEOUT_MS = 2500L
        // Macros: mesmo teto do servidor (passos por atalho).
        const val MACRO_MAX_STEPS = 24
        // Barra fixa de favoritas (Fase 2): 44dp da barra + 4dp de respiro.
        const val MACRO_BAR_TOTAL_DP = 48
        // Janela para nao entrar em PiP ao abrir um seletor/leitor externo.
        const val PIP_SUPPRESS_MS = 4000L
        // Historico de PCs recentes (um toque para reconectar).
        const val RECENTES_MAX = 8
    }

    // Modificadores aceitos no formulario de macro (o servidor filtra de novo).
    private val MOD_KEYS = setOf("ctrl", "alt", "shift", "win")

    private data class Preset(
        val label: String,
        val width: Int,
        val quality: Int,
        val fps: Int,
        val bitrate: Int
    )

    // Fantasminha de capa: cada perfil (Casa/Fora) guarda o seu. O primeiro e'
    // o padrao de quem ainda nao escolheu nenhum dos 9 personalizados.
    private data class Fantasma(
        val id: String,
        val nomeRes: Int,
        val imgRes: Int
    )

    // 30 fps e' o padrao (bateria/calor). Os presets de 60 fps sao opcionais:
    // "Fluida 60" e' o alvo garantido (720p60); "60 exp." e "1080p60" sao
    // experimentais. A qualidade escolhida e' mantida como esta: o servidor
    // nao altera resolucao, fps nem bitrate sozinho.
    private val presets = listOf(
        Preset("Baixa", 960, 55, 30, 2_500_000),
        Preset("Média", 1280, 65, 30, 4_000_000),
        Preset("Alta", 1600, 72, 30, 6_000_000),
        Preset("Máxima", 1920, 80, 30, 8_000_000),
        Preset("Fluida 60", 1280, 65, 60, 6_000_000),
        Preset("60 exp.", 1600, 72, 60, 10_000_000),
        Preset("1080p60", 1920, 80, 60, 12_000_000)
    )

    private val fantasmas = listOf(
        Fantasma("classico", R.string.fantasma_classico, R.drawable.fantasma),
        Fantasma("cafe", R.string.fantasma_cafe, R.drawable.fantasma_cafe),
        Fantasma("caveira", R.string.fantasma_caveira, R.drawable.fantasma_caveira),
        Fantasma("cowboy", R.string.fantasma_cowboy, R.drawable.fantasma_cowboy),
        Fantasma("energetico", R.string.fantasma_energetico, R.drawable.fantasma_energetico),
        Fantasma("feliz", R.string.fantasma_feliz, R.drawable.fantasma_feliz),
        Fantasma("fones", R.string.fantasma_fones, R.drawable.fantasma_fones),
        Fantasma("oculos", R.string.fantasma_oculos, R.drawable.fantasma_oculos),
        Fantasma("oculos2", R.string.fantasma_oculos2, R.drawable.fantasma_oculos2),
        Fantasma("raivoso", R.string.fantasma_raivoso, R.drawable.fantasma_raivoso)
    )

    private lateinit var prefs: SharedPreferences

    private lateinit var connectRoot: View
    private lateinit var remoteRoot: View
    private lateinit var starfield: View
    private lateinit var ghost: ImageView
    private lateinit var personalizarBtn: TextView
    private var bubbleDialog: Dialog? = null
    private lateinit var bubbleView: LinearLayout
    private lateinit var bubbleIcon: ImageView
    private lateinit var bubbleLabel: TextView
    private lateinit var bubbleText: TextView
    private lateinit var bubbleSpark: ImageView
    private lateinit var hostInput: EditText
    private lateinit var portInput: EditText
    private lateinit var pinInput: EditText
    private lateinit var connectBtn: TextView
    private lateinit var scanBtn: TextView
    private lateinit var wakeBtn: TextView
    private lateinit var pairBtn: TextView
    private lateinit var forgetBtn: TextView
    private lateinit var bioBtn: TextView
    private lateinit var connectStatus: TextView
    private lateinit var lastPcCard: View
    private lateinit var lastPcAvatar: ImageView
    private lateinit var lastPcName: TextView
    private lateinit var lastPcChip: TextView
    private lateinit var lastPcInfo: TextView
    private lateinit var lastPcBtn: TextView
    private lateinit var netBtn: TextView
    private lateinit var usbBtn: TextView
    private lateinit var updateBanner: TextView
    private lateinit var profileHomeBtn: TextView
    private lateinit var profileAwayBtn: TextView

    private lateinit var gamepadView: GamepadView
    private lateinit var gamepadBtn: TextView
    private lateinit var touchpadBtn: TextView
    private var gamepadOn = true
    private lateinit var remoteView: RemoteView
    private lateinit var touchpadBg: TouchpadBackgroundView
    private lateinit var audioPill: TextView
    private lateinit var videoSurface: TextureView
    private lateinit var topBar: View
    private lateinit var bottomBar: View
    private lateinit var showBtn: TextView
    private lateinit var pipBtn: TextView
    private lateinit var pipOverlay: TextView
    private lateinit var macroBar: HorizontalScrollView
    private lateinit var macroRow: LinearLayout
    private lateinit var statusText: TextView
    private lateinit var warningBanner: TextView
    private lateinit var uacModeBanner: TextView
    private lateinit var monitorBtn: TextView
    private lateinit var closeBtn: TextView
    private lateinit var modeBtn: TextView
    private lateinit var kbBtn: TextView
    private lateinit var keysBtn: TextView
    private lateinit var qualityBtn: TextView
    private lateinit var latencyBtn: TextView
    private lateinit var dataSaverBtn: TextView
    private lateinit var hideBtn: TextView
    private lateinit var keysPanel: View
    private lateinit var keysRow: LinearLayout
    private lateinit var kbInput: EditText
    private lateinit var filesBtn: TextView
    private lateinit var pastaBtn: TextView
    private lateinit var filesPickBtn: TextView
    private lateinit var moreBtn: TextView
    private lateinit var filesMenu: View
    private lateinit var moreMenu: View
    private lateinit var menuScrim: View
    private var menuOpen: View? = null
    private lateinit var filesPanel: View
    private lateinit var filesTitle: TextView
    private lateinit var filesInfo: TextView
    private lateinit var filesProgress: ProgressBar
    private lateinit var filesOpenBtn: TextView
    private lateinit var filesCloseBtn: TextView
    private lateinit var clipBtn: TextView
    private lateinit var audioBtn: TextView
    private lateinit var displayBtn: TextView
    private lateinit var diagBtn: TextView
    private lateinit var macrosBtn: TextView
    private lateinit var recentesBtn: TextView
    private lateinit var recentesCardBtn: TextView
    private var macroDialog: AlertDialog? = null
    private var recentesDialog: AlertDialog? = null

    // UAC semantico: programa/editor/botoes reais lidos no PC.
    private lateinit var uacPanel: View
    private lateinit var uacProgram: TextView
    private lateinit var uacPublisher: TextView
    private lateinit var uacPath: TextView
    private lateinit var uacQuestion: TextView
    private lateinit var uacStatus: TextView
    private lateinit var uacHold: ProgressBar
    private lateinit var uacDenyBtn: TextView
    private lateinit var uacApproveBtn: TextView
    private lateinit var uacRefreshBtn: TextView
    private lateinit var uacViewBtn: TextView
    private lateinit var uacSecureBackBtn: TextView

    // Fase 2: PiP (so' para acompanhar o video) e barra de macros favoritas.
    private var pipSupported = false
    private var inPip = false
    private var barsVisible = true
    private var barsBeforePip = true
    private var suppressPipUntil = 0L
    private var lastMacroTapAt = 0L
    private var lastWarningKind = ""
    private var lastWarningOn = false
    private var lastWarningControl = ""
    private var lastWarningUac = false

    // Fase 1: modo so' touchpad. Nao persiste entre aberturas do app (o app
    // abre sempre em modo normal); sobrevive a quedas de conexao enquanto a
    // Activity continua aberta.
    private var touchpadOnly = false
    private var touchpadPending = false
    private var touchpadExitPending = false
    private var touchpadUiApplied = false
    private var touchpadPrevMode = RemoteView.MODE_ABS
    private var touchpadHadPrevMode = false
    private var touchpadReturnCodec = "h264"
    private var serverSupportsTouchpad = false
    private val touchpadHandler = Handler(Looper.getMainLooper())
    private val touchpadEnterTimeout = Runnable {
        if (!touchpadPending || touchpadOnly) return@Runnable
        touchpadPending = false
        client?.videoOff = false
        updateTouchpadMenuLabel()
        showTouchpadOldServerNotice()
    }
    private val touchpadExitTimeout = Runnable {
        touchpadExitPending = false
    }

    // UAC: o quadro seguro precisa pertencer ao token do pedido atual.
    private val uacGate = UacFrameGate()
    private var uacActionsAllowed = false
    private var uacViewFailed = false
    private var uacViewingSecure = false
    private var uacViewWantsShow = false
    private var secureViewRequested = false
    private val uacViewTimeout = Runnable {
        if (!uacPromptActive || !approveRequiresSecureFrame() || uacGate.hasSeenCurrent()) {
            return@Runnable
        }
        if (!secureViewRequested) return@Runnable
        uacViewFailed = true
        updateUacCountdown()
        refreshUacActionState()
    }

    private var client: RemoteClient? = null
    private var presetIndex = 1
    private var connected = false
    private var connecting = false
    private var scanning = false
    private var keyboardVisible = false
    private var monitorIndex = 1
    private var monitorCount = 1
    private var latencyMs = 0
    private var inputLatencyMs = 0
    private var diagInfo: JSONObject? = null
    private var serverEncoder = ""
    private var serverVw = 0
    private var serverVh = 0
    private var serverBitrate = 0
    private var fpsNow = 0
    private var requestedFps = 0
    private var deviceName = ""
    // UAC: o PC so' manda `secure_uac_input_ok` na Fase 3. O app pede uma
    // confirmacao por prompt antes de liberar qualquer toque/tecla.
    private var uacSwitchOn = false
    private var uacIdleMinutes = 0
    // Banner do UAC remoto: o usuario pode ocultar mesmo com o modo ativo.
    // Volta a aparecer na proxima conexao (ou quando o modo e' religado).
    private var uacBannerHidden = false
    private var uacPromptActive = false
    private var uacControl = ""
    private var uacGranted = false
    private var uacAsked = false
    private var uacDialog: AlertDialog? = null
    // UAC semantico (Fase 4): o cartao substitui a pergunta generica e manda
    // uma decisao explicita pelo botao real do Windows.
    private var uacSemantic = false
    private var uacToken = ""
    private var uacExpiresAt = 0L
    private var uacBusy = false
    private var uacHoldAnim: ValueAnimator? = null
    private val uacHandler = Handler(Looper.getMainLooper())
    private val uacTick = Runnable { updateUacCountdown() }
    private val uacWatchdog = Runnable {
        if (!uacBusy) return@Runnable
        uacBusy = false
        refreshUacActionState()
        uacStatus.text = "O PC não respondeu. Tente de novo."
    }
    private var resumed = false
    // Fase 7: biometria opcional ao conectar/parear (preferencia do aparelho).
    private var bioBusy = false
    private var bioGen = 0
    private var bioPrompt: BiometricPrompt? = null
    private var approvalDeadline = 0L
    // Fase 7: alerta de nova rede (Wi-Fi <-> dados moveis <-> Tailscale).
    private val connectivity by lazy {
        getSystemService(ConnectivityManager::class.java)
    }
    private var netWatch: ConnectivityManager.NetworkCallback? = null
    private var lastNetKey = ""
    private var lastNetLabel = ""
    private val approvalTick = object : Runnable {
        override fun run() {
            if (approvalDeadline <= 0L) return
            val resta = ((approvalDeadline - System.currentTimeMillis() + 999) / 1000).toInt()
            if (resta <= 0) return
            if (connected) {
                warningBanner.text = "Aguardando aprovação no PC… (${resta}s)"
                warningBanner.visibility = View.VISIBLE
            } else {
                connectStatus.text = "Aguardando aprovação no PC… (${resta}s)"
            }
            ui.postDelayed(this, 500)
        }
    }

    // canal de arquivos (segunda conexao TLS, mesma porta)
    private var fileClient: FileClient? = null
    private var filesSupported = false
    private var filesReady = false
    private var pickAfterReady = false
    private var pickFolderAfterReady = false
    private var pendingFileFetch = false
    // Escolha do SAF feita quando o canal estava fechado: reabre e envia sozinho.
    private var pendingSend: List<FileClient.Picked>? = null
    private var pendingSendTries = 0
    private var lastFileUi = 0L
    private var offerDialog: AlertDialog? = null
    private var offerDialogBatch = 0L
    // Lotes grandes (100 fotos) geram um aviso so', nao 100 toasts/notificacoes.
    private var savedCount = 0
    private var savedBytes = 0L
    private var savedLastName = ""
    private var sentCount = 0
    private var sentBytes = 0L
    private val flushSaved = Runnable { flushSavedSummary() }
    private var activeHost = ""
    private var activePort = 8765
    private var activePin: String? = null
    private var activeFingerprint: String? = null
    private var activeDevice: Pair<String, String>? = null

    private val stopFileService = Runnable { FileTransferService.stop(this) }

    // area de transferencia (texto) pela conexao de controle
    private var clipSupported = false
    private var clipAuto = true
    // perfil "latencia minima" do encoder (preferencia do aparelho)
    private var lowLatency = false

    // som do PC (Opus) pela conexao de controle
    private var audioSupported = false
    private var audioLegacyServer = false
    private var audioOn = false
    private var audioStarting = false

    // tela do PC apagada a pedido do celular (o monitor fisico nao acende so
    // porque o video continua)
    private var pcMonitorOff = false
    private val clipboardManager by lazy {
        getSystemService(ClipboardManager::class.java)
    }
    private val clipHandler = Handler(Looper.getMainLooper())
    private var lastClipSent = ""
    private var lastClipApplied = ""
    private var clipDialog: AlertDialog? = null
    private var clipStatus: TextView? = null
    private val clipPoll = Runnable { sendClipboardFromPhone(false) }
    private val onClipChanged = ClipboardManager.OnPrimaryClipChangedListener {
        if (!connected || !clipSupported || !clipAuto) return@OnPrimaryClipChangedListener
        clipHandler.removeCallbacks(clipPoll)
        clipHandler.postDelayed(clipPoll, 350)
    }

    // video: H.264/HEVC via MediaCodec no TextureView, ou JPEG no RemoteView
    private var h264Supported = false
    private var hevcSupported = false
    // "Economia de dados": preferencia persistente por HEVC (opcional). A
    // opcao so' fica ativa com encoder HEVC por hardware no PC e decoder HEVC
    // no aparelho; H.264 continua sendo o padrao.
    private var dataSaverOn = false
    private var dataSaverSupported = false
    private var videoMode = false
    private var videoCodec = "h264"
    private var videoWidth = 0
    private var videoHeight = 0
    // Mira do gamepad (Fase 2): janela em primeiro plano no PC, normalizada
    // para a captura (x, y, largura, altura). Sem servidor novo, captura toda.
    private var fgRect = floatArrayOf(0f, 0f, 1f, 1f)
    private var decoder: VideoDecoder? = null
    private var surfaceTexture: SurfaceTexture? = null
    private var pendingPair: Pairing.Info? = null
    private val REQ_CAMERA = 1001
    private val REQ_FILES = 4001
    private val REQ_FOLDER = 4003
    private val REQ_NOTIFY = 4002
    private val MAX_RETRIES = 10

    private val sticky = LinkedHashSet<String>()
    private val modButtons = HashMap<String, TextView>()
    private var lastTyped = ""
    private var syncingText = false

    /** 0 = Casa (Wi-Fi local), 1 = Fora (Tailscale/outra rede). */
    private var profile = 0
    private val profileKeys = arrayOf("casa", "fora")

    private val ui = Handler(Looper.getMainLooper())

    /**
     * Ponte entre o leitor de rede e o decoder. O `configure` roda na thread que
     * recebeu o VIDEO_CONFIG (rede ou UI); o `enqueue` so empilha, sem bloquear
     * a leitura do socket.
     */
    private val videoSink = object : RemoteClient.VideoSink {
        override fun onVideoConfig(width: Int, height: Int, csd: ByteArray, codec: String) {
            ui.post {
                // Sempre volta ao video externo: o servidor usa JPEG cru no UAC
                // e retoma o video codificado depois; o `setExternalVideo`
                // idempotente desfaz o ultimo bitmap de UAC que ficaria por cima.
                if (videoMode && width > 0 && height > 0) {
                    videoWidth = width
                    videoHeight = height
                    remoteView.setExternalVideo(width, height)
                }
            }
            val d = decoder ?: return
            try {
                d.configure(width, height, csd, codec)
            } catch (_: Exception) {
                ui.post { handleDecoderFailure(codec) }
            }
        }

        override fun onVideoFrame(data: ByteArray, keyframe: Boolean) {
            decoder?.enqueue(data, keyframe)
        }
    }

    private var retryAttempt = 0
    private var retryAction: Runnable? = null

    // ------------------------------------------------------------ ciclo de vida

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        hideSystemBars()

        prefs = getSharedPreferences("poltergeist", MODE_PRIVATE)

        bindViews()
        setupPip()
        setupImeTracking()
        bottomBar.addOnLayoutChangeListener { _, _, _, _, _, _, _, _, _ ->
            updateMacroBarOffsets()
        }
        checkForUpdates()
        // Fantasminha flutuando na tela de conexao (como no site).
        ghost.startAnimation(AnimationUtils.loadAnimation(this, R.anim.flutuar))

        // Migra o endereco unico antigo para o perfil "Casa" (so na primeira vez).
        if (!prefs.contains("host_casa")) {
            prefs.edit()
                .putString("host_casa", prefs.getString("host", ""))
                .putString("port_casa", prefs.getString("port", "8765"))
                .apply()
        }
        profile = prefs.getInt("perfil", 0).coerceIn(0, 1)
        hostInput.setText(prefs.getString("host_" + profileKeys[profile], ""))
        portInput.setText(prefs.getString("port_" + profileKeys[profile], "8765"))
        pinInput.setText(prefs.getString("pin", ""))
        updateProfileButtons()
        aplicarFantasma()
        syncLinkChips()
        updateLastPcCard()
        presetIndex = prefs.getInt("preset", 1).coerceIn(0, presets.size - 1)
        qualityBtn.text = "Qualidade: ${presets[presetIndex].label}"

        remoteView.listener = this
        remoteView.mode = prefs.getInt("mode", RemoteView.MODE_ABS)
        updateModeLabel()

        // Gamepad de toque (Fase 1): perfil local (Hades embutido) e eventos
        // nativos `kh`/`b` pela mesma conexao do servidor.
        GamepadStore.ensureDefaults(prefs)
        gamepadOn = GamepadStore.isEnabled(prefs)
        gamepadView.profile = GamepadStore.active(prefs)
        gamepadView.keySink = { key, down ->
            val c = client
            if (c != null && !touchpadOnly && (!down || !uacInputBlocked())) c.keyHold(key, down)
        }
        gamepadView.buttonSink = { btn, down ->
            val c = client
            if (c != null && !touchpadOnly && (!down || !uacInputBlocked())) c.button(btn, down)
        }
        gamepadView.aimSink = { ux, uy -> if (!touchpadOnly) aimAt(ux, uy) }
        // Fase 3: o editor do overlay grava no mesmo JSON do perfil do jogo.
        gamepadView.saveSink = { edited ->
            GamepadStore.save(prefs, edited, activate = true)
            toast("Gamepad salvo (${edited.name})")
        }
        updateGamepadLabel()

        // H.264/HEVC: o TextureView fica atras e recebe a mesma matriz de zoom/pan.
        h264Supported = VideoDecoder.isSupported(VideoDecoder.CODEC_H264)
        hevcSupported = VideoDecoder.isSupported(VideoDecoder.CODEC_HEVC)
        remoteView.videoTransform = { matrix ->
            videoSurface.setTransform(matrix)
            // O layer do TextureView so' e' recomposto quando um quadro novo
            // chega; com a tela parada o zoom so' aparecia ao mexer o dedo.
            videoSurface.invalidate()
        }
        videoSurface.surfaceTextureListener = object : TextureView.SurfaceTextureListener {
            override fun onSurfaceTextureAvailable(st: SurfaceTexture, w: Int, h: Int) {
                surfaceTexture = st
                // Surface novo = matriz de zoom/pan precisa ser reaplicada.
                remoteView.resetVideoTransform()
                attachSurfaceSink()
            }

            override fun onSurfaceTextureSizeChanged(st: SurfaceTexture, w: Int, h: Int) {}

            override fun onSurfaceTextureDestroyed(st: SurfaceTexture): Boolean {
                surfaceTexture = null
                decoder?.stop()
                decoder = null
                client?.detachVideoSink()
                return true
            }

            override fun onSurfaceTextureUpdated(st: SurfaceTexture) {}
        }

        connectBtn.setOnClickListener { doConnect() }
        scanBtn.setOnClickListener { scanNetwork() }
        wakeBtn.setOnClickListener { wakeLastPc() }
        pairBtn.setOnClickListener { startQrScan() }
        forgetBtn.setOnClickListener { forgetPc() }
        bioBtn.setOnClickListener { toggleBioLock() }
        profileHomeBtn.setOnClickListener { switchProfile(0) }
        profileAwayBtn.setOnClickListener { switchProfile(1) }
        personalizarBtn.setOnClickListener { showFantasmaDialog() }
        netBtn.setOnClickListener { setLinkMode(usb = false) }
        usbBtn.setOnClickListener { setLinkMode(usb = true) }
        lastPcBtn.setOnClickListener { connectLastPc() }
        closeBtn.setOnClickListener { disconnect() }
        modeBtn.setOnClickListener { toggleMode() }
        kbBtn.setOnClickListener { toggleKeyboard() }
        keysBtn.setOnClickListener {
            closeMenus()
            toggleKeysPanel()
        }
        gamepadBtn.setOnClickListener {
            closeMenus()
            toggleGamepad()
        }
        touchpadBtn.setOnClickListener {
            closeMenus()
            toggleTouchpadOnly()
        }
        audioPill.setOnClickListener { toggleAudio() }
        qualityBtn.setOnClickListener { cycleQuality() }
        latencyBtn.setOnClickListener { toggleLowLatency() }
        dataSaverBtn.setOnClickListener { toggleDataSaver() }
        hideBtn.setOnClickListener { setBarsVisible(false) }
        showBtn.setOnClickListener { setBarsVisible(true) }
        monitorBtn.setOnClickListener { cycleMonitor() }
        filesBtn.setOnClickListener { toggleMenu(filesMenu) }
        moreBtn.setOnClickListener { toggleMenu(moreMenu) }
        filesPickBtn.setOnClickListener {
            closeMenus()
            pickFiles()
        }
        pastaBtn.setOnClickListener {
            closeMenus()
            pickFolder()
        }
        clipBtn.setOnClickListener {
            closeMenus()
            showClipboardDialog()
        }
        audioBtn.setOnClickListener {
            closeMenus()
            toggleAudio()
        }
        displayBtn.setOnClickListener {
            closeMenus()
            togglePcMonitor()
        }
        diagBtn.setOnClickListener {
            closeMenus()
            showDiagnosticsDialog()
        }
        statusText.setOnClickListener { showDiagnosticsDialog() }
        macrosBtn.setOnClickListener {
            closeMenus()
            showMacrosDialog()
        }
        recentesBtn.setOnClickListener {
            closeMenus()
            showRecentesDialog()
        }
        recentesCardBtn.setOnClickListener { showRecentesDialog() }
        menuScrim.setOnClickListener { closeMenus() }
        filesOpenBtn.setOnClickListener { openDownloads() }
        filesCloseBtn.setOnClickListener { hideFilesPanel() }

        clipAuto = prefs.getBoolean("clip_auto", true)
        lowLatency = prefs.getBoolean("low_latency", false)
        dataSaverOn = prefs.getBoolean("data_saver", false)
        refreshBioButton()
        startNetworkWatch()
        if (::latencyBtn.isInitialized) {
            latencyBtn.text = getString(
                if (lowLatency) R.string.latency_min_on else R.string.latency_min_off
            )
        }
        updateDataSaverLabel()
        clipboardManager.addPrimaryClipChangedListener(onClipChanged)

        setupKeyboard()
        buildKeys()
        // Um link recebido enquanto o app estava fechado so deve ser tratado na
        // criacao inicial, nao de novo depois de recriar a activity.
        if (savedInstanceState == null) handleIntent(intent)
    }

    private fun bindViews() {
        connectRoot = findViewById(R.id.connectRoot)
        remoteRoot = findViewById(R.id.remoteRoot)
        starfield = findViewById(R.id.starfield)
        ghost = findViewById(R.id.ghost)
        personalizarBtn = findViewById(R.id.personalizarBtn)
        hostInput = findViewById(R.id.hostInput)
        portInput = findViewById(R.id.portInput)
        pinInput = findViewById(R.id.pinInput)
        connectBtn = findViewById(R.id.connectBtn)
        scanBtn = findViewById(R.id.scanBtn)
        wakeBtn = findViewById(R.id.wakeBtn)
        pairBtn = findViewById(R.id.pairBtn)
        forgetBtn = findViewById(R.id.forgetBtn)
        bioBtn = findViewById(R.id.bioBtn)
        connectStatus = findViewById(R.id.connectStatus)
        lastPcCard = findViewById(R.id.lastPcCard)
        lastPcAvatar = findViewById(R.id.lastPcAvatar)
        lastPcName = findViewById(R.id.lastPcName)
        lastPcChip = findViewById(R.id.lastPcChip)
        lastPcInfo = findViewById(R.id.lastPcInfo)
        lastPcBtn = findViewById(R.id.lastPcBtn)
        netBtn = findViewById(R.id.netBtn)
        usbBtn = findViewById(R.id.usbBtn)
        updateBanner = findViewById(R.id.updateBanner)
        profileHomeBtn = findViewById(R.id.profileHomeBtn)
        profileAwayBtn = findViewById(R.id.profileAwayBtn)

        remoteView = findViewById(R.id.remoteView)
        touchpadBg = findViewById(R.id.touchpadBg)
        audioPill = findViewById(R.id.audioPill)
        videoSurface = findViewById(R.id.videoSurface)
        topBar = findViewById(R.id.topBar)
        bottomBar = findViewById(R.id.bottomBar)
        showBtn = findViewById(R.id.showBtn)
        pipBtn = findViewById(R.id.pipBtn)
        pipOverlay = findViewById(R.id.pipOverlay)
        macroBar = findViewById(R.id.macroBar)
        macroRow = findViewById(R.id.macroRow)
        statusText = findViewById(R.id.statusText)
        warningBanner = findViewById(R.id.warningBanner)
        uacModeBanner = findViewById(R.id.uacModeBanner)
        uacModeBanner.setOnClickListener {
            uacBannerHidden = true
            updateUacModeBanner()
            toast("Aviso do UAC oculto ate' a proxima conexao")
        }
        warningBanner.setOnClickListener {
            if (touchpadOnly && uacPromptActive) {
                if (uacSemantic && uacToken.isNotEmpty()) requestSecureView() else requestUacInfo()
            } else if (uacPromptActive && uacControl == "input" && !uacGranted) {
                askUacPermission()
            }
        }
        monitorBtn = findViewById(R.id.monitorBtn)
        closeBtn = findViewById(R.id.closeBtn)
        modeBtn = findViewById(R.id.modeBtn)
        kbBtn = findViewById(R.id.kbBtn)
        keysBtn = findViewById(R.id.keysBtn)
        qualityBtn = findViewById(R.id.qualityBtn)
        latencyBtn = findViewById(R.id.latencyBtn)
        dataSaverBtn = findViewById(R.id.dataSaverBtn)
        hideBtn = findViewById(R.id.hideBtn)
        keysPanel = findViewById(R.id.keysPanel)
        keysRow = findViewById(R.id.keysRow)
        gamepadView = findViewById(R.id.gamepadView)
        gamepadBtn = findViewById(R.id.gamepadBtn)
        touchpadBtn = findViewById(R.id.touchpadBtn)
        kbInput = findViewById(R.id.kbInput)
        filesBtn = findViewById(R.id.filesBtn)
        pastaBtn = findViewById(R.id.pastaBtn)
        filesPickBtn = findViewById(R.id.filesPickBtn)
        moreBtn = findViewById(R.id.moreBtn)
        filesMenu = findViewById(R.id.filesMenu)
        moreMenu = findViewById(R.id.moreMenu)
        menuScrim = findViewById(R.id.menuScrim)
        filesPanel = findViewById(R.id.filesPanel)
        filesTitle = findViewById(R.id.filesTitle)
        filesInfo = findViewById(R.id.filesInfo)
        filesProgress = findViewById(R.id.filesProgress)
        filesOpenBtn = findViewById(R.id.filesOpenBtn)
        filesCloseBtn = findViewById(R.id.filesCloseBtn)
        clipBtn = findViewById(R.id.clipBtn)
        audioBtn = findViewById(R.id.audioBtn)
        displayBtn = findViewById(R.id.displayBtn)
        diagBtn = findViewById(R.id.diagBtn)
        macrosBtn = findViewById(R.id.macrosBtn)
        recentesBtn = findViewById(R.id.recentesBtn)
        recentesCardBtn = findViewById(R.id.recentesCardBtn)

        uacPanel = findViewById(R.id.uacPanel)
        uacProgram = findViewById(R.id.uacProgram)
        uacPublisher = findViewById(R.id.uacPublisher)
        uacPath = findViewById(R.id.uacPath)
        uacQuestion = findViewById(R.id.uacQuestion)
        uacStatus = findViewById(R.id.uacStatus)
        uacHold = findViewById(R.id.uacHold)
        uacDenyBtn = findViewById(R.id.uacDenyBtn)
        uacApproveBtn = findViewById(R.id.uacApproveBtn)
        uacRefreshBtn = findViewById(R.id.uacRefreshBtn)
        uacViewBtn = findViewById(R.id.uacViewBtn)
        uacSecureBackBtn = findViewById(R.id.uacSecureBackBtn)
        setupUacPanel()
    }

    // ---------------------------------------------------------- atualizacao

    /** Le a ultima release no GitHub e mostra um aviso com link (nunca baixa). */
    private fun checkForUpdates() {
        val salva = prefs.getString("update_version", "").orEmpty()
        if (salva.isNotEmpty() && versaoMaior(salva, versaoAtual())) {
            mostrarAvisoAtualizacao(salva)
        }
        val agora = System.currentTimeMillis()
        if (agora - prefs.getLong("update_check_at", 0L) < UPDATE_CHECK_MS) return

        val versao = versaoAtual()
        Thread {
            var tag: String? = null
            try {
                val conn = (URL(RELEASES_API).openConnection() as HttpURLConnection).apply {
                    connectTimeout = 5000
                    readTimeout = 5000
                    setRequestProperty("User-Agent", "Poltergeist/$versao")
                    setRequestProperty("Accept", "application/vnd.github+json")
                }
                try {
                    if (conn.responseCode == 200) {
                        // Resposta pequena (uma release); o teto evita ler um
                        // corpo arbitrario caso a API seja trocada/sequestrada.
                        val limite = 64 * 1024
                        val sb = StringBuilder()
                        val buf = CharArray(4096)
                        conn.inputStream.bufferedReader().use { reader ->
                            while (sb.length < limite) {
                                val n = reader.read(buf, 0, minOf(buf.size, limite - sb.length))
                                if (n < 0) break
                                sb.append(buf, 0, n)
                            }
                        }
                        tag = JSONObject(sb.toString()).optString("tag_name").ifBlank { null }
                    }
                } finally {
                    conn.disconnect()
                }
            } catch (_: Exception) {
                // Sem rede/API fora: mantem o aviso salvo e tenta no proximo dia.
                return@Thread
            }

            val achado = tag ?: return@Thread
            val nova = achado.trim().removePrefix("v").removePrefix("V")
            prefs.edit().putLong("update_check_at", agora).apply()
            if (nova.isEmpty() || !versaoMaior(nova, versao)) {
                prefs.edit().remove("update_version").apply()
                runOnUiThread {
                    if (::updateBanner.isInitialized) updateBanner.visibility = View.GONE
                }
                return@Thread
            }
            prefs.edit().putString("update_version", nova).apply()
            runOnUiThread { mostrarAvisoAtualizacao(nova) }
        }.apply { isDaemon = true }.start()
    }

    private fun mostrarAvisoAtualizacao(versao: String) {
        if (!::updateBanner.isInitialized) return
        updateBanner.text = "Nova versão v$versao disponível — ver no GitHub"
        updateBanner.visibility = View.VISIBLE
        updateBanner.setOnClickListener {
            try {
                suppressPipBriefly()
                startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(RELEASES_URL)))
            } catch (_: Exception) {
                // Sem navegador: o aviso continua visivel.
            }
        }
    }

    @Suppress("DEPRECATION")
    private fun versaoAtual(): String =
        packageManager.getPackageInfo(packageName, 0).versionName ?: "0"

    /** Compara x.y.z numericamente; ignora sufixo de pre-release. */
    private fun versaoMaior(a: String, b: String): Boolean {
        val pa = a.substringBefore('-').split('.').mapNotNull { it.toIntOrNull() }
        val pb = b.substringBefore('-').split('.').mapNotNull { it.toIntOrNull() }
        if (pa.isEmpty()) return false
        for (i in 0 until maxOf(pa.size, pb.size)) {
            val x = pa.getOrElse(i) { 0 }
            val y = pb.getOrElse(i) { 0 }
            if (x != y) return x > y
        }
        return false
    }

    override fun onDestroy() {
        ui.removeCallbacks(bubbleHide)
        bubbleView.animate().cancel()
        bubbleDialog?.dismiss()
        bubbleDialog = null
        cancelRetry()
        stopFiles()
        clipHandler.removeCallbacks(clipPoll)
        clipboardManager.removePrimaryClipChangedListener(onClipChanged)
        clipDialog?.dismiss()
        clipDialog = null
        clipStatus = null
        macroDialog?.dismiss()
        macroDialog = null
        recentesDialog?.dismiss()
        recentesDialog = null
        stopApprovalCountdown()
        stopNetworkWatch()
        touchpadHandler.removeCallbacks(touchpadEnterTimeout)
        touchpadHandler.removeCallbacks(touchpadExitTimeout)
        uacHandler.removeCallbacks(uacTick)
        uacHandler.removeCallbacks(uacWatchdog)
        uacHandler.removeCallbacks(uacViewTimeout)
        bioGen++
        bioPrompt?.cancelAuthentication()
        bioPrompt = null
        bioBusy = false
        releaseGamepadInputs()
        client?.stop()
        client = null
        decoder?.stop()
        decoder = null
        super.onDestroy()
    }

    override fun onPause() {
        saveProfile()
        resumed = false
        // Minimizou/saiu do app: nada do gamepad ou do touchpad pode ficar
        // preso no PC, e o "Ver tela" do UAC e' desligado ate' voltar.
        releaseGamepadInputs()
        if (touchpadOnly) {
            stopSecureView(notifyServer = true)
            uacGate.clearSeen()
            uacViewFailed = false
            remoteView.clearFrame()
            if (uacPromptActive && uacSemantic) {
                updateUacCountdown()
                refreshUacActionState()
            }
        }
        // Fora da tela, o pedido de UAC tambem vira notificacao: ele expira
        // sozinho em cerca de dois minutos.
        if (uacPromptActive) notifyUac(uacControl)
        super.onPause()
    }

    override fun onResume() {
        super.onResume()
        resumed = true
        refreshBioButton()
        // De volta ao app: a confirmacao e o banner ja' mostram o pedido.
        cancelUacNotification()
        if (touchpadOnly && uacPromptActive && uacSemantic) {
            updateUacCountdown()
            refreshUacActionState()
        }
        // Veio pela notificacao (ou voltou com o pedido aberto e ainda sem
        // decisao): abre a confirmacao de uma vez.
        if (uacPromptActive && !uacAsked && uacControl == "input" && !touchpadOnly) {
            askUacPermission()
        }
        if (!inPip) {
            updatePipParams()
            refreshMacroBar()
            updatePipOverlay()
        }
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (hasFocus) {
            if (!inPip) hideSystemBars()
            // Texto copiado em outro app enquanto o Poltergeist estava atras.
            if (connected && clipSupported && clipAuto && !inPip) {
                clipHandler.removeCallbacks(clipPoll)
                clipHandler.postDelayed(clipPoll, 600)
            }
        }
    }

    /** Android 10/11: Home/Recent Apps chamam onUserLeaveHint; o 12+ usa auto-enter. */
    override fun onUserLeaveHint() {
        super.onUserLeaveHint()
        if (!PipRules.useUserLeaveHintFallback(Build.VERSION.SDK_INT)) return
        if (SystemClock.uptimeMillis() < suppressPipUntil) return
        enterPip()
    }

    override fun onPictureInPictureModeChanged(
        isInPictureInPictureMode: Boolean,
        newConfig: Configuration
    ) {
        super.onPictureInPictureModeChanged(isInPictureInPictureMode, newConfig)
        val entrando = isInPictureInPictureMode && !inPip
        val saindo = !isInPictureInPictureMode && inPip
        inPip = isInPictureInPictureMode
        if (entrando) {
            barsBeforePip = barsVisible
            closeMenus()
            closeKeyboard()
            releaseGamepadInputs()
            applyPipUi()
        } else if (saindo) {
            applyPipUi()
            if (connected) {
                setBarsVisible(barsBeforePip)
                if (uacPromptActive && uacSemantic) {
                    uacPanel.visibility = if (uacViewingSecure) View.GONE else View.VISIBLE
                    updateUacCountdown()
                }
                if (lastWarningOn) {
                    showWarning(lastWarningKind, true, lastWarningControl, lastWarningUac)
                } else {
                    warningBanner.visibility = View.GONE
                }
                updateUacModeBanner()
                updateAudioLabel()
                refreshMacroBar()
            }
            if (resumed) hideSystemBars()
        } else {
            applyPipUi()
        }
        updatePipParams()
    }

    // ------------------------------------------------------------ PiP (Fase 2)

    private fun setupPip() {
        pipSupported = packageManager.hasSystemFeature(PackageManager.FEATURE_PICTURE_IN_PICTURE)
        pipBtn.setOnClickListener { enterPip() }
        pipBtn.visibility = View.GONE
    }

    private fun pipAllowed(): Boolean =
        connected && !touchpadOnly && !touchpadPending && pipSupported

    private fun buildPipParams(autoEnter: Boolean): PictureInPictureParams {
        val largura = if (videoWidth > 0) videoWidth else serverVw
        val altura = if (videoHeight > 0) videoHeight else serverVh
        val (w, h) = PipRules.aspectRatio(largura, altura)
        val builder = PictureInPictureParams.Builder().setAspectRatio(Rational(w, h))
        val rect = Rect()
        if (::remoteRoot.isInitialized && remoteRoot.getGlobalVisibleRect(rect) &&
            rect.width() > 0 && rect.height() > 0
        ) {
            builder.setSourceRectHint(rect)
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            builder.setAutoEnterEnabled(autoEnter && pipAllowed() && !inPip)
        }
        return builder.build()
    }

    /** Atualiza o botao do topo e o auto-enter (Home/Recent Apps no Android 12+). */
    private fun updatePipParams() {
        if (!pipSupported || !::remoteRoot.isInitialized) return
        if (::pipBtn.isInitialized) {
            pipBtn.visibility = if (pipAllowed() && !inPip) View.VISIBLE else View.GONE
        }
        try {
            setPictureInPictureParams(buildPipParams(autoEnter = true))
        } catch (_: Exception) {
            // OEM sem PiP efetivo: segue sem, sem derrubar a sessao.
        }
    }

    private fun enterPip() {
        if (!pipAllowed() || inPip) return
        try {
            if (!enterPictureInPictureMode(buildPipParams(autoEnter = false))) {
                toast(getString(R.string.pip_unavailable))
            }
        } catch (_: Exception) {
            toast(getString(R.string.pip_unavailable))
        }
    }

    /** Abrir seletor/leitor externo nao pode virar PiP no Android 10/11. */
    private fun suppressPipBriefly() {
        suppressPipUntil = SystemClock.uptimeMillis() + PIP_SUPPRESS_MS
    }

    /** No PiP so' fica o video e o aviso compacto; ao sair, a UI volta. */
    private fun applyPipUi() {
        if (!::remoteRoot.isInitialized) return
        if (inPip) {
            topBar.visibility = View.GONE
            bottomBar.visibility = View.GONE
            showBtn.visibility = View.GONE
            keysPanel.visibility = View.GONE
            filesPanel.visibility = View.GONE
            warningBanner.visibility = View.GONE
            uacModeBanner.visibility = View.GONE
            uacPanel.visibility = View.GONE
            uacSecureBackBtn.visibility = View.GONE
            audioPill.visibility = View.GONE
            if (::gamepadView.isInitialized) gamepadView.visibility = View.GONE
            if (::pipBtn.isInitialized) pipBtn.visibility = View.GONE
            if (::macroBar.isInitialized) {
                macroBar.visibility = View.GONE
                updateMacroBarOffsets()
            }
        } else if (connected) {
            topBar.visibility = View.VISIBLE
            if (::pipBtn.isInitialized) {
                pipBtn.visibility = if (pipAllowed()) View.VISIBLE else View.GONE
            }
            if (::gamepadView.isInitialized) {
                gamepadView.visibility =
                    if (gamepadOn && !touchpadOnly) View.VISIBLE else View.GONE
            }
            updateAudioLabel()
            updateUacModeBanner()
            refreshMacroBar()
        }
        updatePipOverlay()
    }

    private fun updatePipOverlay() {
        if (!::pipOverlay.isInitialized) return
        val reconnecting = connected && retryAttempt > 0
        when (PipRules.overlay(inPip, reconnecting, uacPromptActive)) {
            PipRules.Overlay.RECONNECTING -> {
                pipOverlay.text = getString(
                    R.string.pip_reconnecting, retryAttempt.coerceAtLeast(1), MAX_RETRIES
                )
                pipOverlay.visibility = View.VISIBLE
            }
            PipRules.Overlay.UAC -> {
                pipOverlay.text = getString(R.string.pip_uac)
                pipOverlay.visibility = View.VISIBLE
            }
            PipRules.Overlay.NONE -> pipOverlay.visibility = View.GONE
        }
    }

    // ------------------------------------------------------------ pareamento por QR

    override fun onNewIntent(intent: Intent?) {
        super.onNewIntent(intent)
        setIntent(intent)
        handleIntent(intent)
    }

    private fun handleIntent(intent: Intent?) {
        if (intent?.action != Intent.ACTION_VIEW) return
        val raw = intent.data?.toString() ?: return
        val info = Pairing.parse(raw)
        if (info == null) {
            toast("QR inválido ou incompleto")
            showPairHelp(raw)
            return
        }
        // Um link pode vir de qualquer app/navegador, não só da câmera. Confirme
        // antes de conectar: o QR lido dentro do app continua automático.
        AlertDialog.Builder(this)
            .setTitle("Abrir link de pareamento?")
            .setMessage(
                "PC: ${info.name.ifEmpty { info.host }} (${info.host}:${info.port})\n\n" +
                    "Chave: " + LocalCrypto.formatFingerprint(info.fingerprint) + "\n\n" +
                    "Só continue se este link foi exibido no PC que você quer controlar."
            )
            .setPositiveButton("Parear") { _, _ -> handlePairUri(raw) }
            .setNegativeButton("Cancelar", null)
            .setCancelable(false)
            .show()
    }

    private fun startQrScan() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M &&
            checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED
        ) {
            requestPermissions(arrayOf(Manifest.permission.CAMERA), REQ_CAMERA)
            return
        }
        launchScanner()
    }

    private fun launchScanner() {
        try {
            suppressPipBriefly()
            IntentIntegrator(this)
                .setDesiredBarcodeFormats(IntentIntegrator.QR_CODE)
                .setPrompt("Aponte para o QR exibido no PC")
                .setBeepEnabled(false)
                .setOrientationLocked(false)
                .initiateScan()
        } catch (_: Exception) {
            showPairHelp(null)
        }
    }

    override fun onRequestPermissionsResult(
        requestCode: Int,
        permissions: Array<out String>,
        grantResults: IntArray
    ) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode == REQ_NOTIFY) return
        if (requestCode != REQ_CAMERA) return
        if (grantResults.isNotEmpty() && grantResults[0] == PackageManager.PERMISSION_GRANTED) {
            launchScanner()
        } else {
            toast("Sem permissão de câmera: cole o link do QR")
            showPairHelp(null)
        }
    }

    @Deprecated("Deprecated in Java")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        if (requestCode == REQ_FILES) {
            if (resultCode == RESULT_OK) handlePickedFiles(data)
            return
        }
        if (requestCode == REQ_FOLDER) {
            if (resultCode == RESULT_OK) handlePickedFolder(data)
            return
        }
        val result = IntentIntegrator.parseActivityResult(requestCode, resultCode, data)
        if (result != null) {
            val contents = result.contents
            if (contents.isNullOrBlank()) {
                toast("Leitura cancelada")
            } else {
                handlePairUri(contents)
            }
            return
        }
        @Suppress("DEPRECATION")
        super.onActivityResult(requestCode, resultCode, data)
    }

    private fun handlePairUri(raw: String) {
        val info = Pairing.parse(raw)
        if (info == null) {
            toast("QR inválido ou incompleto")
            showPairHelp(raw)
            return
        }
        if (client != null || connecting) {
            toast("Desconecte antes de parear outro PC")
            return
        }

        // QR com IP 100.x e' Tailscale; o resto e' a rede local.
        val novo = if (info.host.startsWith("100.")) 1 else 0
        if (novo != profile) {
            saveProfile()
            profile = novo
            prefs.edit().putInt("perfil", novo).apply()
            updateProfileButtons()
            aplicarFantasma(animar = true)
        }

        hostInput.setText(info.host)
        portInput.setText(info.port.toString())
        pinInput.setText("")
        // O link do QR manda no endereco: loopback e' USB, o resto e' rede.
        val usb = info.host.startsWith("127.")
        prefs.edit()
            .putBoolean("modo_usb_" + profileKeys[profile], usb)
            .apply()
        if (!usb) {
            prefs.edit()
                .putString("host_rede_" + profileKeys[profile], info.host)
                .putString("port_rede_" + profileKeys[profile], info.port.toString())
                .apply()
        }
        syncLinkChips()
        saveProfile()
        connectStatus.text = "QR lido: pareando com ${info.name.ifEmpty { info.host }}…"
        doPairing(info)
    }

    private fun doPairing(info: Pairing.Info) {
        if (client != null || connecting) return
        withBiometric(getString(R.string.bio_title_pair)) {
            if (client != null || connecting) return@withBiometric
            pendingPair = info
            connecting = true
            connectBtn.isEnabled = false
            pairBtn.isEnabled = false
            startClient(
                host = info.host,
                port = info.port,
                pin = null,
                preset = presets[presetIndex],
                fingerprint = info.fingerprint,
                pairToken = info.token
            )
        }
    }

    private fun forgetPc() {
        AlertDialog.Builder(this)
            .setTitle("Esquecer este PC")
            .setMessage(
                "Apaga deste aparelho a chave do PC e o PIN salvo.\n\n" +
                    "Para conectar de novo, leia um novo QR no PC (ou digite o PIN). " +
                    "No PC, use \"Esquecer aparelhos\" para revogar também do outro lado."
            )
            .setPositiveButton("Esquecer") { _, _ ->
                prefs.edit()
                    .remove(spkiKey())
                    .remove(deviceKey())
                    .remove("pin")
                    .apply()
                pinInput.setText("")
                connectStatus.text = "Pareamento apagado. Leia o QR do PC para parear de novo."
                toast("Pareamento apagado")
                updateLastPcCard()
            }
            .setNegativeButton("Cancelar", null)
            .show()
    }

    private fun showPairHelp(prefill: String?) {
        val texto = TextView(this).apply {
            text = "1. No PC, abra o QR de pareamento (ícone da bandeja ou tecla q no console).\n" +
                "2. Aponte a câmera do celular para o QR e abra o link.\n\n" +
                "Se a câmera não abrir, cole o link abaixo:"
            textSize = 14f
            setTextColor(getColor(R.color.muted))
            setPadding(0, 0, 0, dp(10))
        }
        val campo = EditText(this).apply {
            hint = "poltergeist://…"
            setText(prefill.orEmpty())
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI
            maxLines = 3
            background = getDrawable(R.drawable.bg_input)
            setTextColor(getColor(R.color.text))
            setHintTextColor(getColor(R.color.dim))
            textSize = 14f
            setPadding(dp(14), dp(10), dp(14), dp(10))
        }
        val layout = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(20), dp(8), dp(20), 0)
            addView(texto)
            addView(campo)
        }
        AlertDialog.Builder(this)
            .setTitle("Parear por QR")
            .setView(layout)
            .setPositiveButton("Abrir link") { _, _ ->
                handlePairUri(campo.text.toString())
            }
            .setNegativeButton("Cancelar", null)
            .show()
    }

    @Deprecated("Deprecated in Java")
    override fun onBackPressed() {
        if (connected) {
            disconnect()
        } else if (keyboardVisible) {
            toggleKeyboard()
        } else {
            @Suppress("DEPRECATION")
            super.onBackPressed()
        }
    }

    private fun hideSystemBars() {
        @Suppress("DEPRECATION")
        val flags = View.SYSTEM_UI_FLAG_LAYOUT_STABLE or
            View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION or
            View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN or
            View.SYSTEM_UI_FLAG_HIDE_NAVIGATION or
            View.SYSTEM_UI_FLAG_FULLSCREEN or
            View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY
        @Suppress("DEPRECATION")
        window.decorView.systemUiVisibility = flags
    }

    // ------------------------------------------------------------ perfis de endereco

    /** Guarda o que esta nos campos no perfil ativo (host e porta). */
    private fun saveProfile() {
        prefs.edit()
            .putString("host_" + profileKeys[profile], hostInput.text.toString().trim())
            .putString("port_" + profileKeys[profile], portInput.text.toString().trim())
            .apply()
    }

    private fun switchProfile(novo: Int) {
        if (novo == profile) return
        saveProfile()
        profile = novo
        prefs.edit().putInt("perfil", novo).apply()
        hostInput.setText(prefs.getString("host_" + profileKeys[novo], ""))
        portInput.setText(prefs.getString("port_" + profileKeys[novo], "8765"))
        updateProfileButtons()
        aplicarFantasma(animar = true)
        syncLinkChips()
        updateLastPcCard()
        val nomePerfil = getString(if (novo == 0) R.string.profile_home else R.string.profile_away)
        mostrarAviso(
            mensagem = getString(if (novo == 0) R.string.profile_home_hint else R.string.profile_away_hint),
            label = getString(
                R.string.fantasma_popup_label,
                nomePerfil.uppercase(Locale.getDefault())
            ),
            fantasma = fantasmaAtual(),
            destaque = true
        )
    }

    private fun updateProfileButtons() {
        profileHomeBtn.setBackgroundResource(
            if (profile == 0) R.drawable.bg_btn_on else R.drawable.bg_btn
        )
        profileAwayBtn.setBackgroundResource(
            if (profile == 1) R.drawable.bg_btn_on else R.drawable.bg_btn
        )
    }

    // ------------------------------------------------- fantasminhas (perfis)

    private fun fantasmaKey(chave: String = profileKeys[profile]): String = "fantasma_$chave"

    /** Fantasminha salvo no perfil (Casa/Fora); sem escolha salva, o classico. */
    private fun fantasmaAtual(chave: String = profileKeys[profile]): Fantasma {
        val id = prefs.getString(fantasmaKey(chave), "").orEmpty()
        return fantasmas.firstOrNull { it.id == id } ?: fantasmas[0]
    }

    private fun aplicarFantasmaNaImagem(view: ImageView, f: Fantasma, padraoDp: Int, classicoDp: Int) {
        val p = dp(if (f.id == "classico") classicoDp else padraoDp)
        view.setPadding(p, p, p, p)
        view.setImageResource(f.imgRes)
    }

    /** Aplica o fantasminha do perfil ativo na capa e no avatar do PC recente. */
    private fun aplicarFantasma(animar: Boolean = false) {
        val f = fantasmaAtual()
        aplicarFantasmaNaImagem(lastPcAvatar, f, 0, 4)
        if (animar) {
            ghost.animate().cancel()
            ghost.animate().alpha(0f).setDuration(90).withEndAction {
                aplicarFantasmaNaImagem(ghost, f, 0, 20)
                ghost.animate().alpha(1f).setDuration(170).start()
            }.start()
        } else {
            aplicarFantasmaNaImagem(ghost, f, 0, 20)
        }
    }

    private val bubbleHide = Runnable {
        val d = bubbleDialog ?: return@Runnable
        bubbleView.animate()
            .alpha(0f)
            .translationY(dp(14).toFloat())
            .setDuration(200)
            .withEndAction { if (d.isShowing) runCatching { d.dismiss() } }
            .start()
    }

    /** Bolha de aviso do app: criada uma vez e exibida por cima de telas e dialogos. */
    private fun bubble(): Dialog {
        bubbleDialog?.let { return it }
        bubbleView = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setBackgroundResource(R.drawable.bg_popup)
            elevation = dp(12).toFloat()
            setPadding(dp(16), dp(10), dp(18), dp(10))
        }
        bubbleIcon = ImageView(this).apply {
            importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
            scaleType = ImageView.ScaleType.FIT_CENTER
        }
        bubbleView.addView(bubbleIcon, LinearLayout.LayoutParams(dp(40), dp(40)))

        val coluna = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { marginStart = dp(12) }
        }
        bubbleLabel = TextView(this).apply {
            typeface = resources.getFont(R.font.pixelify_sans)
            letterSpacing = 0.12f
            setTextColor(getColor(R.color.accent))
            textSize = 11f
        }
        bubbleText = TextView(this).apply {
            typeface = Typeface.DEFAULT_BOLD
            setTextColor(getColor(R.color.text))
            textSize = 14f
            setLineSpacing(0f, 1.05f)
        }
        coluna.addView(bubbleLabel)
        coluna.addView(bubbleText)
        bubbleView.addView(coluna)

        bubbleSpark = ImageView(this).apply {
            setImageResource(R.drawable.ic_brilhos)
            importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
            layoutParams = LinearLayout.LayoutParams(dp(16), dp(16)).apply { marginStart = dp(12) }
        }
        bubbleView.addView(bubbleSpark)

        val raiz = FrameLayout(this).apply {
            clipChildren = false
            clipToPadding = false
            setPadding(dp(20), 0, dp(20), dp(72))
            addView(
                bubbleView,
                FrameLayout.LayoutParams(
                    FrameLayout.LayoutParams.WRAP_CONTENT,
                    FrameLayout.LayoutParams.WRAP_CONTENT,
                    Gravity.BOTTOM or Gravity.CENTER_HORIZONTAL
                )
            )
        }
        val d = Dialog(this, android.R.style.Theme_Translucent_NoTitleBar)
        d.requestWindowFeature(Window.FEATURE_NO_TITLE)
        d.setContentView(raiz)
        d.setCancelable(false)
        d.setCanceledOnTouchOutside(false)
        d.window?.apply {
            setBackgroundDrawable(ColorDrawable(Color.TRANSPARENT))
            clearFlags(WindowManager.LayoutParams.FLAG_DIM_BEHIND)
            addFlags(
                WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
                    WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE
            )
            setGravity(Gravity.BOTTOM or Gravity.CENTER_HORIZONTAL)
            setLayout(
                WindowManager.LayoutParams.MATCH_PARENT,
                WindowManager.LayoutParams.WRAP_CONTENT
            )
            setWindowAnimations(0)
        }
        bubbleDialog = d
        return d
    }

    /**
     * Aviso flutuante no visual do app. Sem fantasma: bolha compacta com brilhos
     * (substitui todos os Toasts brancos). Com fantasma: icone + rotulo + nome.
     */
    private fun mostrarAviso(
        mensagem: String,
        label: String? = null,
        fantasma: Fantasma? = null,
        destaque: Boolean = false,
        duracao: Long = 1900L
    ) {
        if (Looper.myLooper() != Looper.getMainLooper()) {
            ui.post { mostrarAviso(mensagem, label, fantasma, destaque, duracao) }
            return
        }
        if (isFinishing || isDestroyed) return
        val d = bubble()
        if (label.isNullOrEmpty()) {
            bubbleLabel.visibility = View.GONE
        } else {
            bubbleLabel.visibility = View.VISIBLE
            bubbleLabel.text = label
        }
        bubbleText.text = mensagem.trim()
        bubbleText.maxWidth = dp(250)
        if (fantasma != null) {
            bubbleIcon.layoutParams = LinearLayout.LayoutParams(dp(40), dp(40))
            aplicarFantasmaNaImagem(bubbleIcon, fantasma, 0, 4)
            bubbleSpark.visibility = View.VISIBLE
        } else {
            bubbleIcon.layoutParams = LinearLayout.LayoutParams(dp(22), dp(22))
            bubbleIcon.setImageResource(R.drawable.ic_brilhos)
            bubbleSpark.visibility = View.GONE
        }
        if (destaque) {
            bubbleText.typeface = resources.getFont(R.font.pixelify_sans)
            bubbleText.setTextColor(getColor(R.color.fantasma_forte))
            bubbleText.textSize = 19f
            bubbleText.letterSpacing = 0.02f
        } else {
            bubbleText.typeface = Typeface.DEFAULT_BOLD
            bubbleText.setTextColor(getColor(R.color.text))
            bubbleText.textSize = 14f
            bubbleText.letterSpacing = 0f
        }

        ui.removeCallbacks(bubbleHide)
        bubbleView.animate().cancel()
        bubbleView.alpha = 0f
        bubbleView.translationY = dp(18).toFloat()
        bubbleView.scaleX = 0.94f
        bubbleView.scaleY = 0.94f
        if (!d.isShowing) runCatching { d.show() }
        bubbleView.animate()
            .alpha(1f)
            .translationY(0f)
            .scaleX(1f)
            .scaleY(1f)
            .setDuration(190)
            .setInterpolator(DecelerateInterpolator())
            .start()
        ui.postDelayed(bubbleHide, duracao)
    }

    /** Aviso de troca de fantasminha no visual do app (substitui o Toast branco). */
    private fun mostrarPopupFantasma(f: Fantasma) {
        val nomePerfil = getString(if (profile == 0) R.string.profile_home else R.string.profile_away)
        mostrarAviso(
            mensagem = getString(f.nomeRes),
            label = getString(
                R.string.fantasma_popup_label,
                nomePerfil.uppercase(Locale.getDefault())
            ),
            fantasma = f,
            destaque = true
        )
    }

    /** Caixinha para escolher o fantasminha do perfil ativo (Casa ou Fora). */
    private fun showFantasmaDialog() {
        val chave = profileKeys[profile]
        val nomePerfil = getString(if (profile == 0) R.string.profile_home else R.string.profile_away)
        val selecionado = fantasmaAtual(chave).id
        var dialog: AlertDialog? = null

        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(18), dp(4), dp(18), dp(8))
        }
        box.addView(TextView(this).apply {
            text = getString(R.string.fantasma_dialog_hint, nomePerfil)
            textSize = 13f
            setTextColor(getColor(R.color.muted))
            setPadding(0, 0, 0, dp(10))
        })

        val colunas = 3
        val linhas = (fantasmas.size + colunas - 1) / colunas
        for (lin in 0 until linhas) {
            val row = LinearLayout(this).apply {
                orientation = LinearLayout.HORIZONTAL
                layoutParams = LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT,
                    LinearLayout.LayoutParams.WRAP_CONTENT
                )
            }
            for (col in 0 until colunas) {
                val f = fantasmas.getOrNull(lin * colunas + col)
                if (f == null) {
                    row.addView(View(this).apply {
                        layoutParams = LinearLayout.LayoutParams(0, 1, 1f)
                    })
                    continue
                }
                val ativo = f.id == selecionado
                val tile = LinearLayout(this).apply {
                    orientation = LinearLayout.VERTICAL
                    gravity = Gravity.CENTER_HORIZONTAL
                    setPadding(dp(4), dp(6), dp(4), dp(6))
                    layoutParams = LinearLayout.LayoutParams(
                        0,
                        LinearLayout.LayoutParams.WRAP_CONTENT,
                        1f
                    ).apply { setMargins(dp(3), dp(3), dp(3), dp(3)) }
                    setBackgroundResource(if (ativo) R.drawable.bg_btn_on else R.drawable.bg_btn)
                    isClickable = true
                    isFocusable = true
                }
                tile.addView(ImageView(this).apply {
                    layoutParams = LinearLayout.LayoutParams(dp(62), dp(62))
                    scaleType = ImageView.ScaleType.FIT_CENTER
                    val p = dp(if (f.id == "classico") 8 else 0)
                    setPadding(p, p, p, p)
                    setImageResource(f.imgRes)
                    importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
                })
                tile.addView(TextView(this).apply {
                    text = getString(f.nomeRes)
                    textSize = 11f
                    gravity = Gravity.CENTER
                    maxLines = 1
                    setTextColor(getColor(if (ativo) R.color.accent else R.color.text))
                    setPadding(0, dp(5), 0, 0)
                })
                tile.contentDescription = getString(f.nomeRes) +
                    if (ativo) " (selecionado)" else ""
                tile.setOnClickListener {
                    prefs.edit().putString(fantasmaKey(chave), f.id).apply()
                    aplicarFantasma(animar = true)
                    dialog?.dismiss()
                    mostrarPopupFantasma(f)
                }
                row.addView(tile)
            }
            box.addView(row)
        }

        dialog = AlertDialog.Builder(this)
            .setTitle(getString(R.string.fantasma_dialog_title, nomePerfil))
            .setView(ScrollView(this).apply { addView(box) })
            .setNegativeButton(getString(R.string.macro_close), null)
            .show()
    }

    // -------------------------------------------------- ultimo PC e rede/USB

    /** Realce dos botoes Rede/USB conforme o modo gravado para o perfil. */
    private fun syncLinkChips() {
        val usb = prefs.getBoolean("modo_usb_" + profileKeys[profile], false)
        netBtn.setBackgroundResource(if (usb) R.drawable.bg_btn else R.drawable.bg_btn_on)
        usbBtn.setBackgroundResource(if (usb) R.drawable.bg_btn_on else R.drawable.bg_btn)
    }

    /**
     * Alterna entre o endereco da rede (Wi-Fi/Tailscale) e o tunel USB
     * (`adb reverse`) sem obrigar a redigitar o IP. O endereco da rede fica
     * guardado por perfil.
     */
    private fun setLinkMode(usb: Boolean) {
        val chave = "modo_usb_" + profileKeys[profile]
        if (prefs.getBoolean(chave, false) == usb) return
        val hostAtual = hostInput.text.toString().trim()
        val portAtual = portInput.text.toString().trim().ifEmpty { "8765" }
        if (usb) {
            if (hostAtual.isNotEmpty() && !hostAtual.startsWith("127.")) {
                prefs.edit()
                    .putString("host_rede_" + profileKeys[profile], hostAtual)
                    .putString("port_rede_" + profileKeys[profile], portAtual)
                    .apply()
            }
            hostInput.setText("127.0.0.1")
            portInput.setText("8765")
            toast("USB: rode adb reverse tcp:8765 tcp:8765 no PC")
        } else {
            val rede = prefs.getString("host_rede_" + profileKeys[profile], "").orEmpty()
            hostInput.setText(rede)
            portInput.setText(prefs.getString("port_rede_" + profileKeys[profile], "8765"))
        }
        prefs.edit().putBoolean(chave, usb).apply()
        saveProfile()
        syncLinkChips()
        updateLastPcCard()
    }

    /** Cartao do ultimo PC: reconecta em um toque ou leva ao QR se faltar credencial. */
    private fun connectLastPc() {
        val chave = profileKeys[profile]
        val host = prefs.getString("host_" + chave, "").orEmpty()
        if (host.isEmpty()) return
        if (loadDevice() == null && prefs.getString("pin", "").orEmpty().isEmpty()) {
            startQrScan()
            return
        }
        hostInput.setText(host)
        portInput.setText(prefs.getString("port_" + chave, "8765"))
        syncLinkChips()
        doConnect()
    }

    /**
     * Cartao do ultimo PC do perfil ativo. So' aparece depois de uma conexao
     * de verdade (ou quando ja' existe credencial salva), para nao virar ruido
     * na primeira vez.
     */
    private fun updateLastPcCard() {
        updateRecentesCard()
        updateWakeButton()
        val chave = profileKeys[profile]
        val host = prefs.getString("host_" + chave, "").orEmpty()
        val visto = prefs.getLong("ultimo_" + chave, 0L)
        val pareado = loadDevice() != null
        val temCredencial = pareado || prefs.getString("pin", "").orEmpty().isNotEmpty()
        if (host.isEmpty() || (visto == 0L && !temCredencial)) {
            lastPcCard.visibility = View.GONE
            return
        }
        val port = prefs.getString("port_" + chave, "8765")
        val nome = prefs.getString("nome_" + chave, "").orEmpty()
        val usb = host.startsWith("127.")
        aplicarFantasmaNaImagem(lastPcAvatar, fantasmaAtual(chave), 0, 4)
        lastPcName.text = nome.ifEmpty { if (usb) "PC via USB" else host }
        lastPcChip.text = when {
            pareado -> "pareado"
            temCredencial -> "PIN salvo"
            else -> "sem credencial"
        }
        val quando = if (visto > 0) {
            android.text.format.DateUtils.getRelativeTimeSpanString(
                visto,
                System.currentTimeMillis(),
                android.text.format.DateUtils.MINUTE_IN_MILLIS,
                android.text.format.DateUtils.FORMAT_ABBREV_RELATIVE
            ).toString()
        } else {
            ""
        }
        lastPcInfo.text = buildString {
            append(if (usb) "USB" else "Rede")
            append(" · ").append(host).append(':').append(port)
            if (quando.isNotEmpty()) append(" · ").append(quando)
        }
        lastPcBtn.text = if (temCredencial) "Conectar" else "Parear com QR Code"
        lastPcCard.visibility = View.VISIBLE
    }

    /** Atalho para o historico na tela de conexao (some sem historico). */
    private fun updateRecentesCard() {
        recentesCardBtn.visibility =
            if (loadRecentes().length() > 0) View.VISIBLE else View.GONE
    }

    // --------------------------------------------------- Wake-on-LAN

    private fun wolMacsForProfile(): List<String> =
        WakeOnLan.parseList(prefs.getString("wol_macs_" + profileKeys[profile], ""))

    private fun saveWolMacs(macs: List<String>) {
        val limpos = macs.mapNotNull { WakeOnLan.normalize(it) }.distinct()
        if (limpos.isEmpty()) return
        val chave = "wol_macs_" + profileKeys[profile]
        val texto = limpos.joinToString(",")
        if (prefs.getString(chave, "") != texto) {
            prefs.edit().putString(chave, texto).apply()
        }
    }

    private fun updateWakeButton() {
        if (!::wakeBtn.isInitialized) return
        wakeBtn.visibility = if (wolMacsForProfile().isNotEmpty()) View.VISIBLE else View.GONE
    }

    /** Envia o pacote magico em broadcast na rede local (o PC desligado nao responde). */
    private fun wakeLastPc() {
        val macs = wolMacsForProfile()
        if (macs.isEmpty()) {
            toast("Nenhum MAC salvo. Conecte uma vez com o PC ligado para guardar o Wake-on-LAN.")
            return
        }
        if (!localNetworkAvailable()) {
            toast("Ligue o Wi-Fi na mesma rede do PC para enviar o Wake-on-LAN.")
            return
        }
        val nome = prefs.getString("nome_" + profileKeys[profile], "").orEmpty()
            .ifEmpty { "o PC" }
        wakeBtn.isEnabled = false
        wakeBtn.text = getString(R.string.wake_sending, nome)
        Thread {
            val enviados = WakeOnLan.send(macs)
            ui.post {
                if (isFinishing || isDestroyed) return@post
                wakeBtn.isEnabled = true
                wakeBtn.text = getString(R.string.wake_pc)
                if (enviados > 0) {
                    connectStatus.text =
                        "Wake-on-LAN enviado para $nome. O PC liga em alguns segundos."
                    toast("Pacote mágico enviado para $nome. Aguarde ligar e toque em Conectar.")
                } else {
                    connectStatus.text = "Wake-on-LAN não saiu: verifique o Wi-Fi."
                    toast("Não foi possível enviar o Wake-on-LAN.")
                }
            }
        }.start()
    }

    // --------------------------------------------------- recentes (historico)

    /** Guarda o PC desta sessao no historico: um toque volta para ele. */
    private fun rememberRecent(host: String, port: String, nome: String, dns: String) {
        if (host.isEmpty()) return
        // Sessao USB (127.0.0.1/localhost) nao vira recente: o endereco e' o
        // mesmo para qualquer PC e o cartao "ultimo PC" ja' cobre o caso.
        if (host == "localhost" || host.startsWith("127.")) return
        val lista = loadRecentes()
        val novo = JSONObject()
            .put("h", host)
            .put("p", port)
            .put("n", nome)
            .put("d", dns)
            .put("t", System.currentTimeMillis())
        val final = JSONArray().put(novo)
        for (i in 0 until lista.length()) {
            if (final.length() >= RECENTES_MAX) break
            val item = lista.optJSONObject(i) ?: continue
            if (item.optString("h") == host && item.optString("p") == port) continue
            final.put(item)
        }
        prefs.edit().putString("recentes", final.toString()).apply()
        updateRecentesCard()
    }

    private fun loadRecentes(): JSONArray = try {
        JSONArray(prefs.getString("recentes", "[]") ?: "[]")
    } catch (_: Exception) {
        JSONArray()
    }

    /** Conecta num PC do historico (encerrando a sessao atual, se houver). */
    private fun connectRecent(host: String, porta: String, usb: Boolean) {
        recentesDialog?.dismiss()
        if (client != null) disconnect()
        hostInput.setText(host)
        portInput.setText(porta)
        // Loopback e' USB; o resto e' rede (como no link do QR).
        prefs.edit()
            .putBoolean("modo_usb_" + profileKeys[profile], usb)
            .apply()
        syncLinkChips()
        doConnect()
    }

    /** Historico de PCs: um toque conecta, toque longo remove. */
    private fun showRecentesDialog() {
        recentesDialog?.dismiss()
        val lista = loadRecentes()
        val agora = System.currentTimeMillis()
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(18), dp(8), dp(18), dp(8))
        }
        if (lista.length() == 0) {
            box.addView(TextView(this).apply {
                text = getString(R.string.recentes_empty)
                textSize = 14f
                setPadding(0, dp(8), 0, dp(8))
            })
        } else {
            for (i in 0 until lista.length()) {
                val item = lista.optJSONObject(i) ?: continue
                val host = item.optString("h")
                val porta = item.optString("p", "8765")
                val nome = item.optString("n")
                val dns = item.optString("d")
                val quando = item.optLong("t", 0L)
                val linha = LinearLayout(this).apply {
                    orientation = LinearLayout.VERTICAL
                    setPadding(dp(4), dp(10), dp(4), dp(10))
                }
                linha.addView(TextView(this).apply {
                    text = nome.ifEmpty { host }
                    textSize = 15f
                })
                linha.addView(TextView(this).apply {
                    text = buildString {
                        if (dns.isNotEmpty()) append(dns).append("  ·  ")
                        append(host).append(':').append(porta)
                        if (quando > 0) {
                            append("  ·  ")
                            append(
                                android.text.format.DateUtils.getRelativeTimeSpanString(
                                    quando,
                                    agora,
                                    android.text.format.DateUtils.MINUTE_IN_MILLIS,
                                    android.text.format.DateUtils.FORMAT_ABBREV_RELATIVE
                                )
                            )
                        }
                    }
                    textSize = 12f
                    alpha = 0.7f
                })
                linha.setOnClickListener {
                    connectRecent(host, porta, host.startsWith("127."))
                }
                if (dns.isNotEmpty() && !host.equals(dns, ignoreCase = true)) {
                    // Segundo caminho: o nome estavel do Tailscale, que nao
                    // muda quando o IP do PC muda.
                    linha.addView(plainButton(getString(R.string.recent_use_dns)).apply {
                        textSize = 13f
                        setPadding(dp(4), dp(8), dp(4), dp(4))
                        setOnClickListener {
                            connectRecent(dns, porta, usb = false)
                        }
                    })
                }
                linha.setOnLongClickListener {
                    val atual = loadRecentes()
                    val resto = JSONArray()
                    for (j in 0 until atual.length()) {
                        val outro = atual.optJSONObject(j) ?: continue
                        if (outro.optString("h") == host && outro.optString("p") == porta) continue
                        resto.put(outro)
                    }
                    prefs.edit().putString("recentes", resto.toString()).apply()
                    toast(getString(R.string.recent_removed))
                    showRecentesDialog()
                    true
                }
                box.addView(linha)
            }
        }
        recentesDialog = AlertDialog.Builder(this)
            .setTitle(getString(R.string.recentes))
            .setView(ScrollView(this).apply { addView(box) })
            .setNegativeButton(getString(R.string.macro_close), null)
            .show()
    }

    // ------------------------------------------------------------ conexao

    /** Impressao digital da chave publica salva para o perfil ativo. */
    private fun spkiKey(): String = "spki_" + profileKeys[profile]

    /** Credencial exclusiva deste aparelho, recebida no pareamento por QR. */
    private fun deviceKey(): String = "device_" + profileKeys[profile]

    private fun loadDevice(): Pair<String, String>? {
        val raw = prefs.getString(deviceKey(), "").orEmpty()
        if (raw.isEmpty()) return null
        return try {
            val obj = JSONObject(raw)
            val id = obj.optString("id", "")
            val key = obj.optString("key", "")
            if (id.isNotEmpty() && key.isNotEmpty()) id to key else null
        } catch (_: Exception) {
            null
        }
    }

    private fun doConnect() {
        if (client != null || connecting) return

        val host = hostInput.text.toString().trim()
        if (host.isEmpty()) {
            toast("Informe o IP do PC")
            return
        }
        val port = portInput.text.toString().trim().toIntOrNull() ?: 8765
        val pin = pinInput.text.toString().trim()
        val device = loadDevice()
        if (pin.isEmpty() && device == null) {
            toast("Informe o PIN ou pareie pelo QR do PC")
            return
        }

        withBiometric(getString(R.string.bio_title_connect)) {
            if (client != null || connecting) return@withBiometric
            saveProfile()
            prefs.edit()
                .putString("host", host)
                .putString("port", port.toString())
                .apply()
            if (pin.isNotEmpty()) prefs.edit().putString("pin", pin).apply()

            val preset = presets[presetIndex]
            connectStatus.text = "Conectando em $host:$port…"
            connectBtn.isEnabled = false
            connecting = true

            val saved = prefs.getString(spkiKey(), "").orEmpty()
            if (saved.isNotEmpty()) {
                startClient(host, port, pin.ifEmpty { null }, preset, saved, device = device)
                return@withBiometric
            }

            // Sem chave salva: o QR e' o caminho recomendado. Se o usuario digitou o
            // PIN, faz a sondagem e pede confirmacao explicita da impressao digital.
            if (pin.isEmpty()) {
                connecting = false
                connectBtn.isEnabled = true
                connectStatus.text = "Sem pareamento salvo. Leia o QR do PC ou informe o PIN."
                return@withBiometric
            }
            connectStatus.text = "Verificando o certificado do PC…"
            Thread {
                try {
                    val fingerprint = RemoteClient.probe(host, port)
                    ui.post {
                        if (isFinishing || isDestroyed) return@post
                        showPairingDialog(host, port, pin, preset, fingerprint)
                    }
                } catch (e: Exception) {
                    ui.post {
                        if (isFinishing || isDestroyed) return@post
                        connecting = false
                        connectBtn.isEnabled = true
                        handleFailure(RemoteClient.describe(e, host))
                    }
                }
            }.start()
        }
    }

    // ------------------------------------------------------------ biometria

    private fun bioStatus(): Int = try {
        BiometricManager.from(this).canAuthenticate(
            BiometricManager.Authenticators.BIOMETRIC_WEAK
        )
    } catch (_: Exception) {
        BiometricManager.BIOMETRIC_ERROR_HW_UNAVAILABLE
    }

    private fun refreshBioButton() {
        if (!::bioBtn.isInitialized) return
        val status = bioStatus()
        val ligado = prefs.getBoolean("bio_lock", false)
        when {
            status == BiometricManager.BIOMETRIC_SUCCESS -> {
                bioBtn.visibility = View.VISIBLE
                bioBtn.text = getString(
                    if (ligado) R.string.bio_lock_on else R.string.bio_lock_off
                )
            }
            status == BiometricManager.BIOMETRIC_ERROR_NONE_ENROLLED -> {
                bioBtn.visibility = View.VISIBLE
                bioBtn.text = getString(R.string.bio_lock_unavailable)
            }
            ligado -> {
                // Ligado mas o aparelho perdeu a biometria: deixa desligar.
                bioBtn.visibility = View.VISIBLE
                bioBtn.text = getString(R.string.bio_lock_on)
            }
            else -> bioBtn.visibility = View.GONE
        }
    }

    private fun toggleBioLock() {
        val ligado = prefs.getBoolean("bio_lock", false)
        if (ligado) {
            prefs.edit().putBoolean("bio_lock", false).apply()
            refreshBioButton()
            toast("Biometria ao conectar desligada")
            return
        }
        val status = bioStatus()
        when (status) {
            BiometricManager.BIOMETRIC_SUCCESS -> {
                prefs.edit().putBoolean("bio_lock", true).apply()
                refreshBioButton()
                toast("Biometria ao conectar ligada")
            }
            BiometricManager.BIOMETRIC_ERROR_NONE_ENROLLED -> {
                toast("Cadastre uma digital ou rosto no Android para usar esta trava")
            }
            else -> {
                toast("Biometria indisponível neste aparelho")
                refreshBioButton()
            }
        }
    }

    /**
     * Trava opcional: com "Biometria ao conectar" ligada, so' segue para
     * `action` depois que o Android confirmar a identidade do dono. Cancelar
     * ou falhar nao cai para conexao sem biometria.
     */
    private fun withBiometric(title: String, action: () -> Unit) {
        if (!prefs.getBoolean("bio_lock", false)) {
            action()
            return
        }
        val status = bioStatus()
        if (status != BiometricManager.BIOMETRIC_SUCCESS) {
            val msg = if (status == BiometricManager.BIOMETRIC_ERROR_NONE_ENROLLED) {
                "Biometria não cadastrada no Android; cadastre ou desligue a biometria ao conectar"
            } else {
                "Biometria indisponível; desligue a biometria ao conectar para continuar"
            }
            connectStatus.text = msg
            toast(msg)
            return
        }
        if (bioBusy) return
        bioBusy = true
        val gen = ++bioGen
        try {
            val prompt = BiometricPrompt(
                this,
                mainExecutor,
                object : BiometricPrompt.AuthenticationCallback() {
                    override fun onAuthenticationError(errorCode: Int, errString: CharSequence) {
                        if (gen != bioGen) return
                        bioBusy = false
                        bioPrompt = null
                        if (isFinishing || isDestroyed) return
                        if (errorCode == BiometricPrompt.ERROR_USER_CANCELED ||
                            errorCode == BiometricPrompt.ERROR_CANCELED ||
                            errorCode == BiometricPrompt.ERROR_NEGATIVE_BUTTON
                        ) {
                            connectStatus.text = "Conexão cancelada"
                        } else {
                            connectStatus.text = "Biometria não confirmada: $errString"
                        }
                    }

                    override fun onAuthenticationSucceeded(
                        result: BiometricPrompt.AuthenticationResult
                    ) {
                        if (gen != bioGen) return
                        bioBusy = false
                        bioPrompt = null
                        if (isFinishing || isDestroyed) return
                        action()
                    }
                }
            )
            val info = BiometricPrompt.PromptInfo.Builder()
                .setTitle(title)
                .setSubtitle("Poltergeist")
                .setDescription("Confirme sua identidade para continuar")
                .setNegativeButtonText("Cancelar")
                .setAllowedAuthenticators(BiometricManager.Authenticators.BIOMETRIC_WEAK)
                .build()
            bioPrompt = prompt
            prompt.authenticate(info)
        } catch (_: Exception) {
            if (gen == bioGen) {
                bioBusy = false
                bioPrompt = null
            }
            connectStatus.text = "Biometria indisponível neste aparelho"
            toast("Biometria indisponível neste aparelho")
        }
    }

    private fun stopApprovalCountdown() {
        approvalDeadline = 0L
        ui.removeCallbacks(approvalTick)
    }

    private fun showPairingDialog(
        host: String,
        port: Int,
        pin: String,
        preset: Preset,
        fingerprint: String
    ) {
        AlertDialog.Builder(this)
            .setTitle("Confirmar PC")
            .setMessage(
                "Impressão digital da chave do PC:\n\n" +
                    LocalCrypto.formatFingerprint(fingerprint) +
                    "\n\nConfira com a que aparece no servidor do PC. " +
                    "Se for a primeira conexão, confirme. Se não bater, cancele."
            )
            .setPositiveButton("Confiar e conectar") { _, _ ->
                prefs.edit().putString(spkiKey(), fingerprint).apply()
                startClient(host, port, pin, preset, fingerprint)
            }
            .setNegativeButton("Cancelar") { _, _ ->
                connecting = false
                connectBtn.isEnabled = true
                connectStatus.text = "Conexão cancelada"
            }
            .setCancelable(false)
            .show()
    }

    private fun showMitmDialog(expected: String, actual: String, allowRepair: Boolean = true) {
        val builder = AlertDialog.Builder(this)
            .setTitle("Possível interceptação")
            .setMessage(
                "A chave pública do PC não confere com a esperada.\n\n" +
                    "Esperada:\n" + LocalCrypto.formatFingerprint(expected) + "\n\n" +
                    "Recebida:\n" + LocalCrypto.formatFingerprint(actual) + "\n\n" +
                    (if (allowRepair) {
                        "Alguém pode estar interceptando a conexão. Só re-pareie se " +
                            "você trocou o certificado do servidor de propósito."
                    } else {
                        "O QR não corresponde à chave já salva para este PC. Se você " +
                            "trocou o certificado do servidor de propósito, use " +
                            "\"Esquecer este PC\" e leia um novo QR. Caso contrário, " +
                            "não conecte."
                    })
            )
            .setNegativeButton("Bloquear") { _, _ ->
                connectStatus.text = "Conexão bloqueada: certificado diferente"
            }
            .setCancelable(false)

        if (allowRepair) {
            builder.setPositiveButton("Re-parear") { _, _ ->
                prefs.edit().putString(spkiKey(), actual).apply()
                doConnect()
            }
        }
        builder.show()
    }

    private fun startClient(
        host: String,
        port: Int,
        pin: String?,
        preset: Preset,
        fingerprint: String,
        pairToken: String? = null,
        device: Pair<String, String>? = null
    ) {
        activeHost = host
        activePort = port
        activePin = pin
        activeFingerprint = fingerprint
        activeDevice = device
        val c = RemoteClient(
            host, port, pin, fingerprint,
            preset.width, preset.quality, preset.fps, preset.bitrate,
            pairToken, device?.first, device?.second
        )
        c.offerH264 = h264Supported
        c.offerHevc = hevcSupported
        c.dataSaver = dataSaverOn
        c.clipAuto = clipAuto
        c.lowLatency = lowLatency
        c.videoOff = touchpadOnly
        c.listener = object : RemoteClient.Listener {

            override fun onConnected() {
                if (client !== c) return
                stopApprovalCountdown()
                retryAttempt = 0
                connectBtn.isEnabled = true
                connectStatus.text = ""
                // Aviso do UAC remoto volta a aparecer em cada conexao nova.
                uacBannerHidden = false
                // Lembra a hora da ultima conexao deste perfil (cartao de um toque).
                prefs.edit()
                    .putLong("ultimo_" + profileKeys[profile], System.currentTimeMillis())
                    .apply()
                showRemote()
                resetClipBaseline()
                // O alerta de UAC usa notificacao; pede a permissao ja' na
                // primeira conexao (Android 13+).
                maybeRequestNotifications()
            }

            override fun onPaired(id: String, key: String, name: String) {
                if (client !== c) return
                // A credencial so e' gravada depois que o PC provou ter a chave
                // do QR e o pareamento foi aceito.
                prefs.edit()
                    .putString(spkiKey(), fingerprint)
                    .putString(
                        deviceKey(),
                        JSONObject()
                            .put("id", id)
                            .put("key", key)
                            .put("name", name)
                            .toString()
                    )
                    .apply()
                pendingPair = null
                connectStatus.text = "Pareado com ${name.ifEmpty { host }}"
                toast("Pareado com ${name.ifEmpty { host }}")
            }

            override fun onScreenInfo(info: JSONObject) {
                if (client !== c) return
                deviceName = info.optString("name", "")
                if (deviceName.isNotEmpty()) {
                    prefs.edit()
                        .putString("nome_" + profileKeys[profile], deviceName)
                        .apply()
                }
                // MagicDNS do Tailscale: nome estavel do PC, se o servidor tiver.
                // Servidor antigo nao manda a chave; guarda o que ja' existia.
                val dns = info.optString("dns", "")
                if (dns.isNotEmpty()) {
                    prefs.edit()
                        .putString("dns_" + profileKeys[profile], dns)
                        .apply()
                }
                // Wake-on-LAN: guarda os MACs anunciados pelo servidor novo;
                // servidor antigo nao manda a chave.
                saveWolMacs(WakeOnLan.collect(info.optJSONArray("wol_macs")))
                rememberRecent(
                    hostInput.text.toString().trim(),
                    portInput.text.toString().trim().ifEmpty { "8765" },
                    deviceName,
                    dns.ifEmpty {
                        prefs.getString("dns_" + profileKeys[profile], "").orEmpty()
                    }
                )
                // Mira (Fase 2): retangulo da janela do jogo; servidor antigo
                // nao manda "fg" e fica valendo a captura inteira.
                val fgArr = info.optJSONArray("fg")
                if (fgArr != null && fgArr.length() >= 4) {
                    applyForegroundRect(
                        floatArrayOf(
                            fgArr.optDouble(0, 0.0).toFloat(),
                            fgArr.optDouble(1, 0.0).toFloat(),
                            fgArr.optDouble(2, 1.0).toFloat(),
                            fgArr.optDouble(3, 1.0).toFloat()
                        )
                    )
                }
                monitorCount = info.optInt("monitors", 1)
                monitorIndex = info.optInt("monitor", 1)
                monitorBtn.visibility = if (monitorCount > 1) View.VISIBLE else View.GONE
                monitorBtn.text = "Monitor $monitorIndex"
                requestedFps = info.optInt("fps", 0)
                serverEncoder = info.optString("encoder", serverEncoder)
                serverVw = info.optInt("vw", serverVw)
                serverVh = info.optInt("vh", serverVh)
                serverBitrate = info.optInt("bitrate", serverBitrate)
                updatePipParams()

                filesSupported = info.optBoolean("files_ok", false)
                filesBtn.alpha = if (filesSupported) 1f else 0.45f
                pastaBtn.alpha = if (filesSupported) 1f else 0.45f
                if (info.optInt("files", 0) > 0) ensureFileChannel()

                clipSupported = info.optBoolean("clip_ok", false)
                clipBtn.alpha = if (clipSupported) 1f else 0.45f

                // Servidor antigo nem manda a chave: ai' o problema nao e' o
                // dispositivo de audio do PC, e' a versao do servidor.
                audioLegacyServer = !info.has("audio_ok")
                audioSupported = info.optBoolean("audio_ok", false)
                if (!audioSupported) {
                    audioOn = false
                    audioStarting = false
                    audioHandler.removeCallbacks(audioTimeout)
                }
                updateAudioLabel()

                // Fase 3: aprovacao remota de UAC ligada no PC? Servidor
                // antigo nao manda a chave; trata como desligada.
                val uacLigadoAgora = info.optBoolean("secure_uac_input_ok", false)
                if (uacLigadoAgora && !uacSwitchOn) uacBannerHidden = false
                uacSwitchOn = uacLigadoAgora
                uacIdleMinutes = info.optInt("secure_idle_minutes", 0)
                updateUacModeBanner()

                val codec = info.optString("codec", "jpeg")
                val videoOffOk = info.optBoolean("video_off_ok", false)
                serverSupportsTouchpad = videoOffOk
                // "Economia de dados" so' com HEVC por hardware no PC e
                // decoder HEVC no aparelho. Servidor antigo nao manda a chave;
                // se ele ja' estiver entregando HEVC, permite desligar.
                dataSaverSupported = hevcSupported && (
                    info.optBoolean("data_saver_ok", false) || codec == "hevc"
                )
                // Se o PC caiu para H.264/JPEG (falha ou falta de encoder),
                // desliga a preferencia para refletir o estado real. Servidor
                // antigo nao manda data_saver; nesse caso mantem a escolha.
                if (dataSaverOn && codec != "hevc" &&
                    info.has("data_saver") && !info.optBoolean("data_saver", false)
                ) {
                    dataSaverOn = false
                    prefs.edit().putBoolean("data_saver", false).apply()
                }
                updateDataSaverLabel()
                if (codec == "off" && videoOffOk) {
                    if (touchpadExitPending) {
                        // SCREEN "off" veio da resposta ao view_secure:false na
                        // saida do modo; espera o SCREEN do codec escolhido.
                    } else {
                        // Fase 1: servidor confirmou o modo so' touchpad.
                        enterTouchpadOnlyState()
                    }
                } else {
                    touchpadExitPending = false
                    touchpadHandler.removeCallbacks(touchpadExitTimeout)
                    if (codec == "h264" || codec == "hevc" || codec == "jpeg") {
                        touchpadReturnCodec = codec
                    }
                    var avisarAntigo = false
                    if (touchpadOnly) {
                        // Reconectou no modo so' touchpad, mas o PC mandou video:
                        // servidor antigo (ignorou video_off) ou sem suporte.
                        leaveTouchpadOnlyState(notifyServer = false)
                        avisarAntigo = true
                    } else if (touchpadPending && !videoOffOk) {
                        // Pedido de entrar no modo nao foi confirmado: servidor
                        // antigo nao conhece video_off_ok.
                        touchpadPending = false
                        touchpadHandler.removeCallbacks(touchpadEnterTimeout)
                        client?.videoOff = false
                        updateTouchpadMenuLabel()
                        avisarAntigo = true
                    }
                    if (codec == "h264" || codec == "hevc") {
                        enterVideo(
                            info.optInt("vw", info.optInt("w", 0)),
                            info.optInt("vh", info.optInt("h", 0)),
                            codec
                        )
                    } else {
                        enterJpegMode(false)
                    }
                    if (avisarAntigo) showTouchpadOldServerNotice()
                }

                updateStatus()
            }

            override fun onFrame(bitmap: Bitmap, cursorNx: Float, cursorNy: Float) {
                if (client !== c) return
                if (touchpadOnly) return
                remoteView.setFrame(bitmap, cursorNx, cursorNy)
            }

            override fun onSecureFrame(
                bitmap: Bitmap,
                cursorNx: Float,
                cursorNy: Float,
                tag: Long
            ) {
                if (client !== c) return
                // So' vale se o tag pertence ao pedido de UAC atual; quadro
                // velho/sem tag nunca libera "Aprovar".
                val atual = uacGate.accept(tag)
                if (touchpadOnly) {
                    if (!atual) return
                    uacHandler.removeCallbacks(uacViewTimeout)
                    uacViewFailed = false
                    remoteView.setFrame(bitmap, cursorNx, cursorNy)
                    if (uacPromptActive) {
                        if (uacSemantic && uacViewWantsShow) {
                            // O cartao cobria o centro da tela segura: esconde
                            // para o usuario conferir o pedido de verdade. So'
                            // na primeira vez que ele pediu "Ver tela"; os
                            // quadros seguintes (keepalive) nao roubam o cartao.
                            uacViewWantsShow = false
                            setUacSecureViewing(true)
                            uacPanel.visibility = View.GONE
                        }
                        showWarning("secure_desktop", true, uacControl, true)
                        if (!uacBusy) updateUacCountdown()
                    }
                    refreshUacActionState()
                } else {
                    remoteView.setFrame(bitmap, cursorNx, cursorNy)
                }
            }

            override fun onCursor(cursorNx: Float, cursorNy: Float) {
                if (client !== c) return
                remoteView.setCursor(cursorNx, cursorNy)
            }

            override fun onStats(fps: Int, latencyMs: Int) {
                if (client !== c) return
                fpsNow = fps
                this@MainActivity.latencyMs = latencyMs
                updateStatus()
            }

            override fun onDiagnostics(info: JSONObject) {
                if (client !== c) return
                diagInfo = info
                if (info.has("enc")) serverEncoder = info.optString("enc", serverEncoder)
                if (info.has("bitrate")) {
                    serverBitrate = info.optInt("bitrate", serverBitrate)
                }
                if (info.has("w")) {
                    serverVw = info.optInt("w", serverVw)
                    serverVh = info.optInt("h", serverVh)
                }
            }

            override fun onInputLatency(ms: Int) {
                if (client !== c) return
                inputLatencyMs = ms
            }

            override fun onForegroundRect(rect: FloatArray) {
                if (client !== c) return
                applyForegroundRect(rect)
            }

            override fun onWarning(
                kind: String,
                on: Boolean,
                control: String,
                uac: Boolean
            ) {
                if (client !== c) return
                if (kind == "secure_desktop" && uac) gamepadView.releaseAllInputs()
                if (!on) {
                    // Tela normalizada. O servidor manda `warn` vazio ao limpar
                    // o aviso, entao qualquer confirmacao pendente perde a
                    // validade mesmo sem o tipo "secure_desktop".
                    resetUacPrompt()
                } else if (kind == "secure_desktop") {
                    if (uac) {
                        val novoPrompt = !uacPromptActive
                        uacPromptActive = true
                        uacControl = control
                        if (novoPrompt) {
                            // Cada prompt exige nova confirmacao; ao trocar de
                            // UAC, o consentimento anterior nao vale.
                            uacGranted = false
                            uacAsked = false
                            uacGate.clear()
                            stopSecureView(notifyServer = false)
                            if (touchpadOnly) remoteView.clearFrame()
                            // O cartao semantico, se vier, substitui a pergunta
                            // generica; por isso a pergunta e' adiada um tico.
                            hideUacPanel()
                            alertUacPrompt(control)
                        }
                        if (control != "input") {
                            // Somente leitura: se voltar a liberar, pergunta de novo.
                            // Fecha a confirmacao que ficou aberta: sem entrada,
                            // permitir nao teria efeito.
                            uacGranted = false
                            uacAsked = false
                            uacDialog?.dismiss()
                            uacDialog = null
                        } else if (!uacGranted && !uacAsked && !touchpadOnly) {
                            // Pode chegar depois do aviso (CAPS/link demora um
                            // pouco): pede a confirmacao assim que liberar. No
                            // modo so' touchpad a aprovacao e' pelo cartao.
                            askUacPermissionSoon()
                        }
                    } else {
                        // Bloqueio/login ou agente indisponivel: somente leitura.
                        // Sem confirmacao de que e' o UAC, nada de pedido aberto.
                        uacPromptActive = false
                        uacGranted = false
                        uacControl = ""
                        uacDialog?.dismiss()
                        uacDialog = null
                        hideUacPanel()
                    }
                }
                showWarning(kind, on, control, uac)
                updateUacModeBanner()
                refreshMacroBar()
                updatePipOverlay()
            }

            override fun onUacInfo(info: JSONObject) {
                if (client !== c) return
                applyUacInfo(info)
            }

            override fun onUacResult(ok: Boolean, code: String, message: String) {
                if (client !== c) return
                uacHandler.removeCallbacks(uacWatchdog)
                uacBusy = false
                if (ok) {
                    // O prompt do Windows deve fechar; o proximo aviso confirma.
                    toast("Pedido respondido no PC")
                    hideUacPanel()
                    return
                }
                refreshUacActionState()
                when (code) {
                    "rate_limited" ->
                        uacStatus.text = "Aguarde um instante antes de decidir de novo."
                    "uac_changed" -> {
                        uacStatus.text = "O pedido mudou no PC. Atualizando…"
                        client?.requestUac()
                    }
                    "not_uac", "uac_unavailable" -> hideUacPanel()
                    "denied" ->
                        uacStatus.text = "Aprovação remota desligada no PC."
                    else -> uacStatus.text = message.ifBlank { "O PC recusou a decisão." }
                }
            }

            override fun onAudioStatus(on: Boolean, message: String) {
                if (client !== c) return
                audioHandler.removeCallbacks(audioTimeout)
                audioStarting = false
                audioOn = on
                updateAudioLabel()
                if (!on && message.isNotBlank()) toast(message)
            }

            override fun onApproval(state: String, timeoutSec: Int) {
                if (client !== c) return
                when (state) {
                    "pending" -> {
                        stopApprovalCountdown()
                        val espera = timeoutSec.coerceAtLeast(0)
                        if (espera > 0) {
                            approvalDeadline =
                                System.currentTimeMillis() + espera * 1000L
                            ui.post(approvalTick)
                        } else if (connected) {
                            warningBanner.text = "Aguardando aprovação no PC…"
                            warningBanner.visibility = View.VISIBLE
                        } else {
                            connectStatus.text = "Aguardando aprovação no PC…"
                        }
                    }
                    "approved" -> {
                        stopApprovalCountdown()
                        if (connected) {
                            warningBanner.text = "Aprovado no PC. Reconectando…"
                        } else {
                            connectStatus.text = "Aprovado no PC. Conectando…"
                        }
                    }
                }
            }

            override fun onFilesAvailable(count: Int, from: String) {
                if (client !== c) return
                if (count <= 0) return
                if (filesSupported && connected) {
                    toast("O PC quer enviar $count arquivo(s)")
                    // As ofertas so' saem quando um canal de arquivos abre; se o
                    // atual esta ocioso, reabre para buscá-las.
                    val atual = fileClient
                    if (atual == null) {
                        ensureFileChannel()
                    } else if (!atual.isBusy) {
                        reopenFileChannel()
                    } else {
                        pendingFileFetch = true
                    }
                }
            }

            override fun onClipboard(text: String) {
                if (client !== c) return
                applyClipboardFromPc(text)
            }

            override fun onClipboardStatus(message: String) {
                if (client !== c) return
                val atual = clipStatus
                if (atual != null) atual.text = "PC: $message"
                else toast("Área de transferência: $message")
            }

            override fun onError(message: String) {
                if (client !== c) return
                handleFailure(message)
            }

            override fun onDropped(message: String) {
                if (client !== c) return
                if (connected) scheduleRetry(host, port, pin, fingerprint) else handleFailure(message)
            }

            override fun onFingerprintMismatch(expected: String, actual: String) {
                if (client !== c) return
                cancelRetry()
                stopFiles()
                val eraPareamento = pendingPair != null
                pendingPair = null
                client = null
                c.stop()
                connected = false
                connecting = false
                connectBtn.isEnabled = true
                pairBtn.isEnabled = true
                resetTouchpadOnlyState()
                resetTransientUi()
                resetVideo()
                requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED
                connectRoot.visibility = View.VISIBLE
                remoteRoot.visibility = View.GONE
                starfield.visibility = View.VISIBLE
                connectStatus.text = "Conexão bloqueada: a chave do PC não confere"
                showMitmDialog(expected, actual, allowRepair = !eraPareamento)
                if (inPip) finish()
            }

            override fun onClosed() {
                if (client !== c) return
                handleFailure("conexão encerrada")
            }
        }

        client = c
        connecting = false
        c.start()
    }

    private fun showRemote() {
        connected = true
        connectRoot.visibility = View.GONE
        starfield.visibility = View.GONE
        remoteRoot.visibility = View.VISIBLE
        remoteView.resetZoom()
        requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
        resetTransientUi()
        // Reconexao no modo so' touchpad: mantem o fundo estatico ate' o
        // SCREEN confirmar (ou ate' o aviso de servidor antigo).
        remoteView.setTouchpadOnly(touchpadOnly)
        touchpadBg.visibility = if (touchpadOnly) View.VISIBLE else View.GONE
        updateTouchpadMenuLabel()
        setBarsVisible(true)
        updatePipParams()
        refreshMacroBar()
        updatePipOverlay()
        if (inPip) applyPipUi()
        updateStatus()
    }

    // ------------------------------------------------------------ video H.264/HEVC

    private fun codecLabel(codec: String = videoCodec): String =
        if (codec == VideoDecoder.CODEC_HEVC) "HEVC" else "H.264"

    /** Texto e estado visual de "Economia de dados" (HEVC opcional). */
    private fun updateDataSaverLabel() {
        if (!::dataSaverBtn.isInitialized) return
        dataSaverBtn.text = getString(
            when {
                !dataSaverSupported -> R.string.data_saver_unavailable
                dataSaverOn -> R.string.data_saver_on
                else -> R.string.data_saver_off
            }
        )
        dataSaverBtn.alpha = if (dataSaverSupported) 1f else 0.45f
    }

    /**
     * Liga/desliga "Economia de dados" (HEVC). So' aparece ativa quando o PC
     * anunciou decoder HEVC por hardware + aparelho decodifica; o servidor
     * ainda valida o pedido e mantem H.264 se algo faltar.
     */
    private fun toggleDataSaver() {
        if (touchpadOnly) {
            toast(getString(R.string.touchpad_only_codec_blocked))
            return
        }
        if (!dataSaverSupported) {
            toast(getString(R.string.data_saver_unavailable_hint))
            return
        }
        if (!connected) return
        dataSaverOn = !dataSaverOn
        prefs.edit().putBoolean("data_saver", dataSaverOn).apply()
        updateDataSaverLabel()
        if (dataSaverOn) client?.requestHevc() else client?.requestH264()
    }

    private fun enterVideo(width: Int, height: Int, codec: String) {
        videoCodec = if (codec == VideoDecoder.CODEC_HEVC) {
            VideoDecoder.CODEC_HEVC
        } else {
            VideoDecoder.CODEC_H264
        }
        videoMode = true
        if (width > 0 && height > 0 && (width != videoWidth || height != videoHeight)) {
            videoWidth = width
            videoHeight = height
            remoteView.setExternalVideo(width, height)
        }
        videoSurface.visibility = View.VISIBLE
        attachSurfaceSink()
        updatePipParams()
    }

    /** Cria/reaproveita o decoder e liga o sink assim que o Surface existe. */
    private fun attachSurfaceSink() {
        if (!videoMode) return
        val c = client ?: return
        val st = surfaceTexture ?: return
        if (decoder == null) {
            decoder = VideoDecoder(st, { client?.requestKeyframe() }) { w, h ->
                ui.post {
                    if (videoMode && w > 0 && h > 0 &&
                        (w != videoWidth || h != videoHeight)
                    ) {
                        videoWidth = w
                        videoHeight = h
                        remoteView.setExternalVideo(w, h)
                    }
                }
            }
        }
        c.attachVideoSink(videoSink)
    }

    /**
     * Volta ao JPEG. Se o decoder falhou, avisa o servidor para ele trocar o
     * codec (`{"t":"r","video":"jpeg"}`); se foi o servidor que avisou, so limpa.
     */
    private fun enterJpegMode(notifyServer: Boolean) {
        val estava = videoMode
        videoMode = false
        if (estava) {
            client?.detachVideoSink()
            decoder?.stop()
            decoder = null
            videoSurface.visibility = View.GONE
            videoSurface.setTransform(Matrix())
            remoteView.clearExternalVideo()
        }
        if (notifyServer && estava) client?.requestJpeg()
        updatePipParams()
    }

    /**
     * Decoder recusou a configuracao. HEVC e' opcional: tenta H.264 antes de
     * cair para JPEG (o servidor troca e manda SCREEN + VIDEO_CONFIG novos).
     */
    private fun handleDecoderFailure(codec: String) {
        if (!videoMode) return
        if (codec == VideoDecoder.CODEC_HEVC && h264Supported) {
            client?.requestH264()
        } else {
            fallbackToJpeg()
        }
    }

    private fun fallbackToJpeg() {
        if (!videoMode) return
        enterJpegMode(true)
        toast("Vídeo (H.264/HEVC) indisponível neste aparelho; usando JPEG")
    }

    /** Limpa decoder/Surface ao sair da sessao (desconexao, erro, troca de PC). */
    private fun resetVideo() {
        videoMode = false
        videoCodec = VideoDecoder.CODEC_H264
        videoWidth = 0
        videoHeight = 0
        decoder?.stop()
        decoder = null
        videoSurface.visibility = View.GONE
        videoSurface.setTransform(Matrix())
        remoteView.clearExternalVideo()
    }

    /** Fecha teclado virtual e painel de teclas para a proxima sessao comecar limpa. */
    private fun resetTransientUi() {
        closeKeyboard()
        closeMenus()
        keysPanel.visibility = View.GONE
        keysBtn.setBackgroundResource(R.drawable.bg_btn)
        warningBanner.visibility = View.GONE
        uacSwitchOn = false
        uacBannerHidden = false
        resetUacPrompt()
        uacModeBanner.visibility = View.GONE
        touchpadPending = false
        touchpadExitPending = false
        touchpadHandler.removeCallbacks(touchpadEnterTimeout)
        touchpadHandler.removeCallbacks(touchpadExitTimeout)
        serverSupportsTouchpad = false
        audioOn = false
        audioStarting = false
        audioLegacyServer = false
        audioHandler.removeCallbacks(audioTimeout)
        updateAudioLabel()
        dataSaverSupported = false
        updateDataSaverLabel()
        hideFilesPanel()
        if (::gamepadView.isInitialized) {
            gamepadView.resetUi()
            gamepadView.visibility =
                if (gamepadOn && connected && !touchpadOnly && !inPip) View.VISIBLE else View.GONE
        }
        updateGamepadLabel()
        updateTouchpadMenuLabel()
        lastWarningOn = false
        lastWarningKind = ""
        refreshMacroBar()
        updatePipParams()
        updatePipOverlay()
    }

    // ------------------------------------------------------- modo so' touchpad
    //
    // Fase 1: o celular vira touchpad e o PC para de capturar/codificar/enviar
    // video. O estado nao e' persistido: o app abre sempre em modo normal. Ele
    // sobrevive a uma queda de conexao enquanto a Activity continua aberta
    // (o cliente novo reconecta com `video_off` no HELLO).

    private fun updateTouchpadMenuLabel() {
        if (!::touchpadBtn.isInitialized) return
        touchpadBtn.text = getString(
            if (touchpadOnly) R.string.touchpad_only_on else R.string.touchpad_only_off
        )
        touchpadBtn.alpha = if (touchpadPending) 0.55f else 1f
    }

    private fun showTouchpadOldServerNotice() {
        toast(getString(R.string.touchpad_only_old_server))
    }

    private fun toggleTouchpadOnly() {
        if (!connected) return
        if (touchpadPending) return
        if (touchpadExitPending) return
        if (touchpadOnly) {
            leaveTouchpadOnlyState(notifyServer = true)
            return
        }
        if (!serverSupportsTouchpad) {
            showTouchpadOldServerNotice()
            return
        }
        val c = client ?: return
        // Guarda o codec que estava valendo para voltar nele sem reconectar.
        touchpadReturnCodec = if (videoMode) videoCodec else "jpeg"
        touchpadPending = true
        c.videoOff = true
        c.requestVideoOff()
        updateTouchpadMenuLabel()
        updatePipParams()
        touchpadHandler.removeCallbacks(touchpadEnterTimeout)
        touchpadHandler.postDelayed(touchpadEnterTimeout, TOUCHPAD_ENTER_TIMEOUT_MS)
    }

    /** SCREEN confirmou `codec: "off"`: apaga video, mostra fundo e forca touchpad. */
    private fun enterTouchpadOnlyState() {
        val entrando = !touchpadOnly
        touchpadPending = false
        touchpadHandler.removeCallbacks(touchpadEnterTimeout)
        if (entrando) {
            // Solta o que o gamepad segurava antes de desligar os sinks.
            gamepadView.releaseAllInputs()
            touchpadPrevMode = remoteView.mode
            touchpadHadPrevMode = true
            // O servidor zera `secure_view` ao desligar o video; o quadro
            // seguro antigo (se houver) nao vale como "visto" neste modo.
            resetSecureViewState()
            uacGate.clearSeen()
            if (uacPromptActive) remoteView.clearFrame()
        }
        touchpadOnly = true
        client?.videoOff = true
        // Para e destroi o decoder H.264/HEVC; limpa o ultimo quadro JPEG.
        videoMode = false
        videoWidth = 0
        videoHeight = 0
        client?.detachVideoSink()
        decoder?.stop()
        decoder = null
        videoSurface.visibility = View.GONE
        videoSurface.setTransform(Matrix())
        if (entrando) {
            remoteView.clearExternalVideo()
            remoteView.setTouchpadOnly(true)
            remoteView.clearFrame()
            fpsNow = 0
        } else {
            remoteView.setTouchpadOnly(true)
        }
        remoteView.mode = RemoteView.MODE_TOUCHPAD
        touchpadBg.visibility = View.VISIBLE
        touchpadUiApplied = true
        // Gamepad nao opera sem video: solta, esconde e avisa no menu.
        gamepadView.releaseAllInputs()
        gamepadView.visibility = View.GONE
        updateGamepadLabel()
        updateTouchpadMenuLabel()
        updateModeLabel()
        updateAudioLabel()
        if (::audioPill.isInitialized) audioPill.visibility = View.VISIBLE
        if (uacPromptActive) {
            showWarning("secure_desktop", true, uacControl, true)
            if (uacSemantic) {
                updateUacCountdown()
            }
        }
        refreshUacActionState()
        updateStatus()
        updatePipParams()
        refreshMacroBar()
    }

    /** Sai do modo: restaura gesto/gamepad e pede o video de volta sem reconectar. */
    private fun leaveTouchpadOnlyState(notifyServer: Boolean) {
        val era = touchpadOnly
        touchpadOnly = false
        touchpadPending = false
        touchpadHandler.removeCallbacks(touchpadEnterTimeout)
        if (era) {
            if (touchpadHadPrevMode) {
                remoteView.mode = touchpadPrevMode
                touchpadHadPrevMode = false
            }
            stopSecureView(notifyServer = notifyServer && connected)
            uacGate.clearSeen()
            uacViewFailed = false
            remoteView.clearFrame()
            fpsNow = 0
        }
        remoteView.setTouchpadOnly(false)
        touchpadBg.visibility = View.GONE
        touchpadUiApplied = false
        if (::audioPill.isInitialized) audioPill.visibility = View.GONE
        if (::gamepadView.isInitialized) {
            gamepadView.visibility =
                if (gamepadOn && connected) View.VISIBLE else View.GONE
        }
        updateGamepadLabel()
        updateTouchpadMenuLabel()
        updateModeLabel()
        val c = client
        if (c != null) {
            c.videoOff = false
            if (notifyServer) {
                // Evita que o SCREEN "off" (resposta ao view_secure:false)
                // seja confundido com uma confirmacao de entrada no modo.
                touchpadExitPending = true
                touchpadHandler.removeCallbacks(touchpadExitTimeout)
                touchpadHandler.postDelayed(touchpadExitTimeout, TOUCHPAD_EXIT_TIMEOUT_MS)
                c.requestVideoOn(touchpadReturnCodec)
            }
        }
        if (connected) {
            if (uacPromptActive) {
                if (uacSemantic) uacPanel.visibility = View.VISIBLE
                updateUacCountdown()
            }
            refreshUacActionState()
            updateStatus()
        }
        updatePipParams()
        refreshMacroBar()
    }

    /** Fim da sessao (desconectar, falha, chave errada): esquece o modo. */
    private fun resetTouchpadOnlyState() {
        val era = touchpadOnly
        touchpadOnly = false
        touchpadPending = false
        touchpadExitPending = false
        touchpadHandler.removeCallbacks(touchpadEnterTimeout)
        touchpadHandler.removeCallbacks(touchpadExitTimeout)
        resetSecureViewState()
        uacGate.clear()
        if (era && touchpadHadPrevMode) {
            remoteView.mode = touchpadPrevMode
        }
        touchpadHadPrevMode = false
        touchpadUiApplied = false
        if (::remoteView.isInitialized) {
            remoteView.setTouchpadOnly(false)
            remoteView.clearFrame()
        }
        if (::touchpadBg.isInitialized) touchpadBg.visibility = View.GONE
        if (::audioPill.isInitialized) audioPill.visibility = View.GONE
        updateTouchpadMenuLabel()
        if (::gamepadBtn.isInitialized) updateGamepadLabel()
        if (::modeBtn.isInitialized) updateModeLabel()
        if (::macroBar.isInitialized) {
            refreshMacroBar()
            updatePipParams()
        }
    }

    /** Solta tudo o que o gamepad segurou (teclas/botoes) antes de pausar ou cair. */
    private fun releaseGamepadInputs() {
        if (::gamepadView.isInitialized) gamepadView.releaseAllInputs()
        client?.releaseInputs()
    }

    private fun toggleGamepad() {
        if (touchpadOnly) {
            toast(getString(R.string.touchpad_only_gamepad_blocked))
            return
        }
        gamepadOn = !gamepadOn
        GamepadStore.setEnabled(prefs, gamepadOn)
        gamepadView.releaseAllInputs()
        gamepadView.visibility =
            if (gamepadOn && connected && !touchpadOnly && !inPip) View.VISIBLE else View.GONE
        updateGamepadLabel()
        refreshMacroBar()
    }

    private fun updateGamepadLabel() {
        if (!::gamepadBtn.isInitialized) return
        if (touchpadOnly) {
            gamepadBtn.text = getString(R.string.touchpad_only_gamepad_needs_video)
            gamepadBtn.alpha = 0.45f
        } else {
            gamepadBtn.text = getString(if (gamepadOn) R.string.gamepad_on else R.string.gamepad_off)
            gamepadBtn.alpha = 1f
        }
    }

    /**
     * Queda de rede com a sessao aberta: mantem a tela remota e tenta de novo com
     * espera crescente (1s ... 15s). Autentica com a credencial do aparelho, se houver
     * (gravada no pareamento por QR); sem ela, reenvia o PIN digitado. O token do QR e'
     * de uso unico e nunca e' reenviado. Recusas do servidor (aparelho nao reconhecido,
     * PIN errado, bloqueio) chegam por onError, e chave diferente por
     * onFingerprintMismatch: nenhuma passa por aqui.
     */
    private fun scheduleRetry(host: String, port: Int, pin: String?, fingerprint: String) {
        stopApprovalCountdown()
        if (retryAttempt >= MAX_RETRIES) {
            retryAttempt = 0
            handleFailure("conexão perdida")
            return
        }
        client?.stop()
        client = null
        // Queda de rede: o modo so' touchpad continua ligado para a reconexao
        // (o novo cliente manda `video_off` no HELLO), mas nada de pedido
        // pendente ou "Ver tela" da conexao antiga fica valendo.
        touchpadPending = false
        touchpadExitPending = false
        touchpadHandler.removeCallbacks(touchpadEnterTimeout)
        touchpadHandler.removeCallbacks(touchpadExitTimeout)
        stopSecureView(notifyServer = false)
        uacGate.clearSeen()
        if (touchpadOnly) remoteView.clearFrame()
        updateTouchpadMenuLabel()
        val delay = minOf(1000L shl retryAttempt, 15000L)
        retryAttempt++
        warningBanner.text = "Reconectando… ($retryAttempt/$MAX_RETRIES)"
        warningBanner.visibility = if (inPip) View.GONE else View.VISIBLE
        val action = Runnable {
            retryAction = null
            if (connected && client == null) {
                startClient(host, port, pin, presets[presetIndex], fingerprint, device = loadDevice())
            }
        }
        retryAction = action
        ui.postDelayed(action, delay)
        updatePipOverlay()
    }

    private fun cancelRetry() {
        retryAction?.let { ui.removeCallbacks(it) }
        retryAction = null
        retryAttempt = 0
    }

    private fun handleFailure(message: String) {
        cancelRetry()
        stopApprovalCountdown()
        stopFiles()
        releaseGamepadInputs()
        val c = client
        client = null
        c?.stop()
        connected = false
        connecting = false
        pendingPair = null
        connectBtn.isEnabled = true
        pairBtn.isEnabled = true
        resetTouchpadOnlyState()
        resetTransientUi()
        resetVideo()
        requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED
        connectRoot.visibility = View.VISIBLE
        remoteRoot.visibility = View.GONE
        starfield.visibility = View.VISIBLE
        val dica = hintForFailure(message)
        connectStatus.text = if (dica != null) "Falha: $message\n$dica" else "Falha: $message"
        // Numa janelinha PiP nao da' para reconectar: fecha o PiP e volta.
        if (inPip) finish()
    }

    /** Dica curta baseada no erro real e no endereco — so cita Tailscale quando faz sentido. */
    private fun hintForFailure(message: String): String? {
        val host = hostInput.text.toString().trim()
        val porta = portInput.text.toString().trim().ifEmpty { "8765" }
        val viaTailscale = host.startsWith("100.")
        val porNome = host.isNotEmpty() &&
            !host.contains(":") &&
            !host.matches(Regex("^[0-9]{1,3}(\\.[0-9]{1,3}){3}$"))
        // Nome MagicDNS anunciado pelo PC: endereco que nao muda com o IP.
        val dns = prefs.getString("dns_" + profileKeys[profile], "").orEmpty()
        val dicaDns = if (dns.isNotEmpty() && !host.equals(dns, ignoreCase = true)) {
            "No Tailscale este PC é $dns — tente conectar por esse nome."
        } else {
            null
        }

        return when {
            message.contains("endereco invalido", ignoreCase = true) && porNome ->
                "O celular não resolveu $host. Se é o nome do Tailscale, ligue o " +
                    "Tailscale (MagicDNS) no celular e tente de novo."

            message.contains("muitas tentativas", ignoreCase = true) ->
                "Muitas tentativas erradas. Espere o tempo indicado e confira o PIN."

            message.contains("aprovacao", ignoreCase = true) &&
                message.contains("expirou", ignoreCase = true) ->
                "O pedido de aprovação expirou no PC. Tente de novo e toque em " +
                    "Aprovar na janela do PC."

            message.contains("negada", ignoreCase = true) ->
                "A conexão foi negada no PC. Peça para aprovar na janela do PC " +
                    "ou desligue \"Exigir aprovação no PC\"."

            message.contains("bloqueado", ignoreCase = true) &&
                message.contains("PC", ignoreCase = true) ->
                "Este aparelho está bloqueado no PC. Espere o bloqueio acabar " +
                    "ou use \"Limpar\" na janela do PC."

            message.contains("limite de sessoes", ignoreCase = true) ->
                "O PC atingiu o limite de sessões simultâneas configurado na janela do PC."

            message.contains("limite de duracao", ignoreCase = true) ->
                "O PC encerrou a sessão pelo limite de duração configurado na janela do PC."

            message.contains("modo viagem", ignoreCase = true) ->
                "O PC está em modo viagem: conecte pelo Tailscale (perfil Fora) " +
                    "ou pelo cabo USB."

            message.contains("pin", ignoreCase = true) ||
                message.contains("autentic", ignoreCase = true) ->
                "O PIN tem que ser o mesmo configurado no PC (server.py --set-pin)."

            message.contains("TLS 1.3", ignoreCase = true) ->
                "TLS 1.3 exige Android 10 ou mais novo e o servidor atualizado."

            message.contains("certificado", ignoreCase = true) ||
                message.contains("intercept", ignoreCase = true) ->
                "A chave do PC não confere. Se você não trocou o certificado, não conecte."

            message.contains("TLS", ignoreCase = true) ->
                "O PC precisa estar rodando o servidor com TLS (sem --no-tls)."

            message.contains("recusada", ignoreCase = true) ||
                message.contains("tempo esgotado", ignoreCase = true) ->
                dicaDns ?: if (viaTailscale)
                    "Ligue o Tailscale no celular (sem economia de bateria) e confira se o PC aparece online."
                else
                    "No PC: o servidor esta rodando e o firewall liberado? Teste $host:$porta"

            message.contains("alcancavel", ignoreCase = true) ||
                message.contains("invalido", ignoreCase = true) ->
                dicaDns ?: if (viaTailscale)
                    "O IP 100.x so responde com o Tailscale ligado nos dois aparelhos."
                else
                    "O celular precisa estar no mesmo Wi-Fi do PC, ou use 127.0.0.1 no USB."

            else -> null
        }
    }

    private fun disconnect() {
        cancelRetry()
        stopApprovalCountdown()
        stopFiles()
        releaseGamepadInputs()
        val c = client
        client = null
        c?.stop()
        connected = false
        connecting = false
        pendingPair = null
        connectBtn.isEnabled = true
        pairBtn.isEnabled = true
        remoteView.resetZoom()
        resetPcMonitor()
        diagInfo = null
        inputLatencyMs = 0
        resetTouchpadOnlyState()
        resetTransientUi()
        resetVideo()
        requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED
        connectRoot.visibility = View.VISIBLE
        remoteRoot.visibility = View.GONE
        starfield.visibility = View.VISIBLE
        connectStatus.text = "Desconectado"
        syncLinkChips()
        updateLastPcCard()
        if (inPip) finish()
    }

    /** Caixa de diagnostico: numeros reais do PC + RTT de entrada medido no app. */
    private fun showDiagnosticsDialog() {
        if (!connected) return
        val d = diagInfo
        val sb = StringBuilder()
        val codec = when {
            touchpadOnly -> "Só touchpad (vídeo desligado)"
            videoMode -> codecLabel()
            else -> "JPEG"
        }
        val enc = if (touchpadOnly) "-" else serverEncoder.ifEmpty { "?" }
        sb.appendLine("Video: $codec ($enc) ${serverVw}x${serverVh}")
        sb.appendLine(
            "Economia de dados (HEVC): " + when {
                !dataSaverSupported -> "indisponivel"
                dataSaverOn -> "ligada"
                else -> "desligada"
            }
        )
        if (d != null) {
            // Confirma qual codec o PC realmente esta usando (inclusive "off").
            sb.appendLine("Codec no PC (stats): ${d.optString("codec", "?")}")
            sb.appendLine(
                "FPS: ${d.optString("fps", "?")} (alvo ${d.optInt("target", requestedFps)})"
            )
            sb.appendLine(
                "Bitrate: ${d.optString("kbps", "?")} kbps " +
                    "(alvo ${d.optInt("bitrate", serverBitrate) / 1000} kbps)"
            )
            sb.appendLine(
                "Encode: ${d.optString("enc_ms", "?")} ms  -  " +
                    "Captura: ${d.optString("cap_ms", "?")} ms  -  " +
                    "Grab: ${d.optString("grab_ms", "?")} ms"
            )
            sb.appendLine("Fila de envio: ${d.optInt("queue", 0) / 1024} KB")
            val rtt = d.optDouble("rtt", -1.0)
            sb.appendLine(
                "RTT (ping): " + if (rtt >= 0) "${"%.0f".format(rtt)} ms" else "-"
            )
        } else {
            sb.appendLine("Aguardando telemetria do PC (servidor antigo nao manda)...")
        }
        sb.appendLine(
            "Entrada (ultimo evento): " +
                if (inputLatencyMs > 0) "$inputLatencyMs ms" else "-"
        )
        sb.appendLine("FPS no app: $fpsNow  -  RTT do ping: $latencyMs ms")
        AlertDialog.Builder(this)
            .setTitle(R.string.diagnostics)
            .setMessage(sb.toString().trim())
            .setPositiveButton("OK", null)
            .show()
    }

    private fun updateStatus() {
        if (!connected) return
        val parts = ArrayList<String>(4)
        if (deviceName.isNotEmpty()) parts.add(deviceName)
        if (touchpadOnly) {
            parts.add("Só touchpad")
            parts.add("$latencyMs ms")
            statusText.text = parts.joinToString("  •  ")
            return
        }
        parts.add(if (videoMode) codecLabel() else "JPEG")
        if (videoMode && requestedFps > 0) {
            // fps real / fps pedido: deixa claro quando o PC nao acompanha.
            parts.add("$fpsNow/$requestedFps fps")
        } else {
            parts.add("$fpsNow fps")
        }
        parts.add("$latencyMs ms")
        statusText.text = parts.joinToString("  •  ")
    }

    /** Banner sobre o video: avisa sem bloquear gestos nem derrubar a sessao. */
    private fun showWarning(kind: String, on: Boolean, control: String, uac: Boolean) {
        if (!on) {
            lastWarningOn = false
            warningBanner.visibility = View.GONE
            updateUacModeBanner()
            updatePipOverlay()
            refreshMacroBar()
            return
        }
        val texto = when (kind) {
            "secure_desktop" -> when {
                touchpadOnly && uac && uacSemantic && uacViewingSecure ->
                    "UAC: tela segura do pedido atual. Toque em Voltar ao pedido."
                touchpadOnly && uac && uacSemantic && uacGate.hasSeenCurrent() ->
                    "UAC: confira o pedido e segure Aprovar, ou Negue."
                touchpadOnly && uac && uacSemantic ->
                    "UAC: toque em Ver tela para conferir o pedido."
                touchpadOnly && uac ->
                    "UAC: pedido de administrador no PC."
                uac && uacSemantic ->
                    "UAC: confira o programa abaixo. Aprovar: segure."
                uac && control == "input" && uacGranted ->
                    "UAC: toque em Sim/Não no vídeo."
                uac && control == "input" ->
                    "UAC: toque para liberar o controle."
                uac ->
                    "UAC: somente visualização."
                else ->
                    "Tela protegida: controle indisponível."
            }
            "admin_window" ->
                if (control == "input")
                    "Janela de administrador: controle ativo."
                else
                    "Janela de administrador: cliques ignorados."
            else -> return
        }
        lastWarningKind = kind
        lastWarningOn = true
        lastWarningControl = control
        lastWarningUac = uac
        warningBanner.text = texto
        warningBanner.setBackgroundResource(
            if (kind == "secure_desktop" && uac &&
                (uacSemantic || (control == "input" && uacGranted))
            )
                R.drawable.bg_danger
            else
                R.drawable.bg_warning
        )
        // No PiP o banner nao cabe: o aviso vira o overlay compacto.
        warningBanner.visibility = if (inPip) View.GONE else View.VISIBLE
        updateUacModeBanner()
        updatePipOverlay()
        refreshMacroBar()
    }

    // ------------------------------------------------------ UAC semantico
    //
    // O PC le o consent.exe por UI Automation e manda programa, editor e os
    // botoes reais. O app so' mostra Negar/Aprovar quando os dois botoes foram
    // reconhecidos; qualquer falha mantem o espelho antigo (toque por
    // coordenada) e o aviso de somente leitura.

    // Aprovar exige segurar o botao: o gesto de toque e' tratado aqui e o
    // clique sintetico (performClick) nao decide nada. Por isso o lint de
    // "performClick no toque" nao se aplica.
    @SuppressLint("ClickableViewAccessibility")
    private fun setupUacPanel() {
        uacDenyBtn.setOnClickListener { decideUac(false) }
        uacApproveBtn.setOnTouchListener { _, event ->
            when (event.actionMasked) {
                MotionEvent.ACTION_DOWN -> {
                    if (uacActionsAllowed && uacSemantic && !uacBusy &&
                        uacToken.isNotEmpty() && canApproveNow()
                    ) {
                        startUacHold()
                        true
                    } else {
                        false
                    }
                }

                MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                    val ativo = uacActionsAllowed && uacSemantic && !uacBusy &&
                        uacToken.isNotEmpty() && canApproveNow()
                    cancelUacHold()
                    ativo
                }

                else -> false
            }
        }
        uacRefreshBtn.setOnClickListener { requestUacInfo() }
        uacViewBtn.setOnClickListener { requestSecureView() }
        uacSecureBackBtn.setOnClickListener {
            // Volta da tela segura para o cartao; "Aprovar" so' continua
            // liberado porque o quadro do pedido atual ja' foi visto.
            setUacSecureViewing(false)
            uacPanel.visibility = if (uacSemantic) View.VISIBLE else View.GONE
            if (uacPromptActive && uacSemantic) {
                updateUacCountdown()
            }
            refreshUacActionState()
        }
    }

    private fun applyUacInfo(info: JSONObject) {
        if (info.length() == 0 || !uacPromptActive) {
            // O pedido ja' terminou (ou o PC nao tem detalhes): nada a decidir.
            hideUacPanel()
            return
        }
        val token = info.optString("token", "")
        val pode = info.optBoolean("can_decide", false) && token.isNotEmpty()
        val programa = info.optString("program", "").trim()
        val editor = info.optString("publisher", "").trim()
        val caminho = info.optString("path", "").trim()

        uacBusy = false
        cancelUacHold()
        uacHold.visibility = View.GONE
        uacApproveBtn.text = getString(R.string.uac_approve)
        uacProgram.text = programa.ifBlank { "Programa não identificado" }
        uacPublisher.text = "Editor: $editor"
        uacPublisher.visibility = if (editor.isNotEmpty()) View.VISIBLE else View.GONE
        uacPath.text = caminho
        uacPath.visibility = if (caminho.isNotEmpty()) View.VISIBLE else View.GONE

        if (pode) {
            uacQuestion.text = "Permitir esta alteração no PC?"
            uacStatus.text = ""
            val restante = info.optInt("expires_in", 0).coerceIn(5, 600)
            uacExpiresAt = SystemClock.elapsedRealtime() + restante * 1000L
        } else {
            uacQuestion.text = "Não foi possível ler este pedido no PC."
            uacStatus.text = info.optString("reason", "")
                .ifBlank { "Use o espelho: toque no botão do UAC na tela." }
            uacExpiresAt = 0
        }
        uacSemantic = pode
        uacToken = if (pode) token else ""
        // No PiP o cartao nao cabe: fica so' o indicador compacto/notificacao
        // e a decisao acontece ao expandir a janelinha.
        uacPanel.visibility = if (inPip) View.GONE else View.VISIBLE
        if (pode) {
            val tokenMudou = uacGate.setToken(token)
            if (tokenMudou) {
                uacHandler.removeCallbacks(uacViewTimeout)
                uacViewFailed = false
                if (touchpadOnly) {
                    // Quadro do pedido anterior nao vale para o pedido novo.
                    setUacSecureViewing(false)
                    remoteView.clearFrame()
                    if (secureViewRequested) requestSecureView()
                }
            }
        } else {
            uacGate.clear()
            setUacSecureViewing(false)
            stopSecureView(notifyServer = touchpadOnly && connected)
        }
        setUacActions(pode)
        if (pode) {
            // O cartao e' a propria confirmacao: dispensa a pergunta antiga.
            uacDialog?.dismiss()
            uacDialog = null
            uacAsked = true
            if (touchpadOnly && uacViewingSecure) {
                // Atualizacao do mesmo pedido enquanto a tela segura esta' aberta.
                uacPanel.visibility = View.GONE
            }
            updateUacCountdown()
        } else {
            uacHandler.removeCallbacks(uacTick)
        }
        showWarning("secure_desktop", true, uacControl, true)
        updateUacModeBanner()
        refreshMacroBar()
        updatePipOverlay()
    }

    private fun hideUacPanel() {
        uacHandler.removeCallbacks(uacTick)
        uacHandler.removeCallbacks(uacWatchdog)
        uacHandler.removeCallbacks(uacViewTimeout)
        cancelUacHold()
        uacPanel.visibility = View.GONE
        uacSemantic = false
        uacToken = ""
        uacActionsAllowed = false
        uacBusy = false
        uacExpiresAt = 0
        uacGate.clear()
        setUacSecureViewing(false)
        stopSecureView(notifyServer = touchpadOnly && connected)
        // Sem cartao de UAC, o quadro seguro nao fica pendurado no fundo.
        if (touchpadOnly && ::remoteView.isInitialized) remoteView.clearFrame()
        if (uacPromptActive) showWarning("secure_desktop", true, uacControl, true)
        refreshMacroBar()
        updatePipOverlay()
    }

    private fun setUacActions(pode: Boolean) {
        uacActionsAllowed = pode
        refreshUacActionState()
    }

    /** Contagem regressiva do pedido: o PC tambem expira o pedido sozinho. */
    private fun updateUacCountdown() {
        uacHandler.removeCallbacks(uacTick)
        if (!uacSemantic || uacPanel.visibility != View.VISIBLE) return
        val restante = ((uacExpiresAt - SystemClock.elapsedRealtime()) / 1000).toInt()
        if (restante <= 0) {
            setUacActions(false)
            uacStatus.text = "Expirou. Atualize se o PC ainda pedir."
            return
        }
        if (!uacBusy) {
            val dica = uacViewStatusText()
            uacStatus.text = if (dica != null) {
                "$dica Expira em ${restante}s."
            } else {
                "Expira em ${restante}s."
            }
        }
        uacHandler.postDelayed(uacTick, 1000)
    }

    private fun startUacHold() {
        cancelUacHold()
        uacHold.visibility = View.VISIBLE
        uacHold.progress = 0
        uacApproveBtn.text = getString(R.string.uac_holding)
        uacStatus.text = "Continue segurando…"
        val anim = ValueAnimator.ofInt(0, 100).setDuration(UAC_HOLD_MS)
        anim.addUpdateListener { uacHold.progress = it.animatedValue as Int }
        anim.addListener(object : AnimatorListenerAdapter() {
            override fun onAnimationEnd(animation: Animator) {
                if (uacHoldAnim !== animation) return
                uacHoldAnim = null
                if (uacHold.progress >= 100) decideUac(true)
            }
        })
        uacHoldAnim = anim
        anim.start()
    }

    private fun cancelUacHold() {
        val anim = uacHoldAnim
        uacHoldAnim = null
        uacHold.visibility = View.GONE
        uacHold.progress = 0
        if (anim != null) {
            anim.cancel()
            if (!uacBusy) {
                uacApproveBtn.text = getString(R.string.uac_approve)
                if (uacSemantic) uacStatus.text = "Segure 1 s para aprovar."
            }
        }
    }

    private fun decideUac(approve: Boolean) {
        if (!uacSemantic || uacBusy || uacToken.isEmpty()) return
        val c = client
        if (c == null || !connected) {
            toast("Sem conexão com o PC")
            return
        }
        if (approve && approveRequiresSecureFrame() && !uacGate.hasSeenCurrent()) {
            // Modo so' touchpad: sem ver a tela segura do pedido atual, nao
            // aprova (quadro velho/sem tag nao libera).
            uacStatus.text = getString(R.string.uac_view_needed)
            refreshUacActionState()
            return
        }
        uacBusy = true
        cancelUacHold()
        refreshUacActionState()
        uacApproveBtn.text = if (approve) getString(R.string.uac_approving) else getString(R.string.uac_approve)
        uacStatus.text = if (approve) getString(R.string.uac_approving_pc) else getString(R.string.uac_denying)
        vibrateUac()
        c.decideUac(approve, uacToken)
        uacHandler.removeCallbacks(uacWatchdog)
        uacHandler.postDelayed(uacWatchdog, UAC_RESULT_TIMEOUT_MS)
    }

    private fun requestUacInfo() {
        val c = client
        if (c == null || !connected) return
        uacStatus.text = getString(R.string.uac_reading)
        c.requestUac()
    }

    // ---------------------------------------------- UAC no modo so' touchpad
    //
    // Sem video, "Aprovar" so' libera depois que o quadro seguro do pedido
    // atual (tag ligado ao token) apareceu na tela via "Ver tela". Um quadro
    // antigo, sem tag ou de outro pedido nunca conta.

    private fun approveRequiresSecureFrame(): Boolean = touchpadOnly && uacSemantic

    private fun canApproveNow(): Boolean =
        !approveRequiresSecureFrame() || uacGate.hasSeenCurrent()

    private fun resetSecureViewState() {
        uacHandler.removeCallbacks(uacViewTimeout)
        secureViewRequested = false
        uacViewFailed = false
        uacViewWantsShow = false
        setUacSecureViewing(false)
    }

    /** Enquanto o usuario olha a tela segura, o cartao sai da frente. */
    private fun setUacSecureViewing(on: Boolean) {
        uacViewingSecure = on
        if (::uacSecureBackBtn.isInitialized) {
            uacSecureBackBtn.visibility =
                if (on && touchpadOnly && uacPromptActive) View.VISIBLE else View.GONE
        }
    }

    private fun stopSecureView(notifyServer: Boolean) {
        val era = secureViewRequested
        resetSecureViewState()
        if (notifyServer && era && connected) client?.setViewSecure(false)
    }

    private fun requestSecureView() {
        if (!connected || !touchpadOnly) return
        val c = client ?: return
        if (!uacPromptActive || !uacSemantic || uacToken.isEmpty() || uacBusy) return
        secureViewRequested = true
        uacViewWantsShow = true
        uacViewFailed = false
        c.setViewSecure(true)
        uacHandler.removeCallbacks(uacViewTimeout)
        uacHandler.postDelayed(uacViewTimeout, UAC_VIEW_TIMEOUT_MS)
        updateUacCountdown()
        refreshUacActionState()
    }

    private fun uacViewStatusText(): String? {
        if (!approveRequiresSecureFrame()) return null
        return when {
            uacGate.hasSeenCurrent() -> getString(R.string.uac_view_seen)
            uacViewFailed -> getString(R.string.uac_view_unavailable)
            secureViewRequested -> getString(R.string.uac_view_waiting)
            else -> getString(R.string.uac_view_needed)
        }
    }

    private fun refreshUacActionState() {
        if (!::uacDenyBtn.isInitialized) return
        val pode = uacActionsAllowed && uacSemantic && uacToken.isNotEmpty()
        uacDenyBtn.visibility = if (pode) View.VISIBLE else View.GONE
        uacApproveBtn.visibility = if (pode) View.VISIBLE else View.GONE
        uacRefreshBtn.visibility = if (pode) View.GONE else View.VISIBLE
        uacViewBtn.visibility = if (pode && touchpadOnly) View.VISIBLE else View.GONE
        uacDenyBtn.isEnabled = pode && !uacBusy
        val libera = canApproveNow()
        uacApproveBtn.isEnabled = pode && !uacBusy && libera
        uacApproveBtn.alpha = if (pode && libera) 1f else 0.45f
        uacViewBtn.isEnabled = pode && !uacBusy
        if (!uacBusy) uacApproveBtn.text = getString(R.string.uac_approve)
    }

    /** Adia a pergunta generica: o cartao semantico pode chegar no mesmo tick. */
    private fun askUacPermissionSoon() {
        ui.postDelayed({ if (!uacSemantic) askUacPermission() }, 350)
    }

    /** Fase 3: o UAC so' aceita toque/tecla depois desta confirmacao explicita. */
    private fun askUacPermission() {
        if (!connected || isFinishing) return
        // Com o cartao semantico na tela, decidir pelos botoes reais e' a
        // confirmacao: nao ha' motivo para a pergunta generica.
        if (uacSemantic) return
        if (touchpadOnly) return
        if (uacDialog?.isShowing == true) return
        uacAsked = true
        uacDialog = AlertDialog.Builder(this)
            .setTitle("Permitir controle deste UAC?")
            .setMessage(
                "Este pedido de administrador está aberto no PC. Quem controlar " +
                    "este celular poderá aprovar a elevação e abrir programas como " +
                    "administrador.\n\nPermita apenas se foi você quem abriu o pedido."
            )
            .setPositiveButton("Permitir") { _, _ ->
                uacGranted = true
                showWarning("secure_desktop", true, uacControl, true)
            }
            .setNegativeButton("Só visualizar") { _, _ ->
                uacGranted = false
                showWarning("secure_desktop", true, uacControl, true)
            }
            .setOnCancelListener {
                uacGranted = false
                showWarning("secure_desktop", true, uacControl, true)
            }
            .create()
        uacDialog?.show()
    }

    private fun resetUacPrompt() {
        uacPromptActive = false
        uacGranted = false
        uacAsked = false
        uacControl = ""
        uacDialog?.dismiss()
        uacDialog = null
        hideUacPanel()
        cancelUacNotification()
        updateUacModeBanner()
        refreshMacroBar()
        updatePipOverlay()
    }

    /** Banner permanente enquanto a aprovacao remota de UAC esta' ligada no PC. */
    private fun updateUacModeBanner() {
        // Fica no mesmo lugar do aviso de tela protegida: quando ha' um aviso
        // mais especifico na tela, o aviso tem prioridade (sem sobreposicao).
        val mostrar = connected && !inPip && uacSwitchOn && !uacPromptActive &&
            !uacBannerHidden && warningBanner.visibility != View.VISIBLE
        uacModeBanner.text = if (uacIdleMinutes > 0)
            "⚠ UAC remoto · desliga em $uacIdleMinutes min  ✕"
        else
            "⚠ UAC remoto ativo  ✕"
        uacModeBanner.visibility = if (mostrar) View.VISIBLE else View.GONE
    }

    /** Sem confirmacao (ou em somente-leitura), nada de toque/tecla vai ao UAC. */
    private fun uacInputBlocked(): Boolean =
        uacPromptActive &&
            (uacSemantic || !uacGranted || uacControl != "input")

    // ------------------------------------------------------ alerta de UAC
    //
    // O UAC se fecha sozinho em ~2 min. So' o banner nao basta: vibra para
    // chamar atencao e, com o app fora da tela, deixa uma notificacao.

    private fun alertUacPrompt(control: String) {
        vibrateUac()
        if (!resumed) notifyUac(control)
        // Se o aviso nao trouxe os detalhes (app reaberto no meio do pedido ou
        // servidor antigo), pede uma leitura nova assim que a tela assentar.
        ui.postDelayed({
            if (uacPromptActive && uacPanel.visibility != View.VISIBLE) requestUacInfo()
        }, 800)
    }

    private fun vibrateUac() {
        // Nao Perturbe "silencio total" e' um pedido explicito do usuario: nada
        // de vibracao. Fora disso, vibra mesmo com o toque em silencio (o
        // pedido de UAC expira em ~2 min; perder o aviso e' pior).
        val nm = getSystemService(NotificationManager::class.java)
        if (nm.currentInterruptionFilter == NotificationManager.INTERRUPTION_FILTER_NONE) return
        val vibrador = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            getSystemService(VibratorManager::class.java).defaultVibrator
        } else {
            @Suppress("DEPRECATION")
            getSystemService(Vibrator::class.java)
        }
        if (!vibrador.hasVibrator()) return
        // Dois pulsos curtos: distinto de uma notificacao comum.
        vibrador.vibrate(VibrationEffect.createWaveform(longArrayOf(0, 220, 120, 220), -1))
    }

    @SuppressLint("MissingPermission")
    private fun notifyUac(control: String) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
            checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) !=
            PackageManager.PERMISSION_GRANTED
        ) {
            return
        }
        val nm = getSystemService(NotificationManager::class.java)
        if (nm.getNotificationChannel(UAC_CHANNEL) == null) {
            nm.createNotificationChannel(
                NotificationChannel(
                    UAC_CHANNEL,
                    "Pedidos de administrador (UAC)",
                    NotificationManager.IMPORTANCE_HIGH
                ).apply {
                    description = "Pedido de administrador aberto no PC"
                    enableVibration(false)
                }
            )
        }
        val texto = if (control == "input")
            "Abra o Poltergeist e confirme para responder. O pedido expira em cerca de 2 minutos."
        else
            "Somente visualização neste PC. Ligue a aprovação remota para responder."
        val abrir = PendingIntent.getActivity(
            this,
            0,
            Intent(this, MainActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
        )
        val notificacao = Notification.Builder(this, UAC_CHANNEL)
            .setSmallIcon(R.drawable.ic_stat_uac)
            .setContentTitle("Pedido de administrador no PC")
            .setContentText(texto)
            .setStyle(Notification.BigTextStyle().bigText(texto))
            .setCategory(Notification.CATEGORY_ALARM)
            .setAutoCancel(true)
            .setOnlyAlertOnce(true)
            .setContentIntent(abrir)
            .build()
        nm.notify(UAC_NOTIFICATION_ID, notificacao)
    }

    private fun cancelUacNotification() {
        getSystemService(NotificationManager::class.java).cancel(UAC_NOTIFICATION_ID)
    }

    // ------------------------------------------------------------ arquivos

    /**
     * Abre a segunda conexao TLS (mesma porta) que carrega as transferencias.
     * O video e os toques continuam na conexao de controle.
     */
    private fun ensureFileChannel() {
        if (!connected || !filesSupported) return
        if (fileClient != null) return
        val fingerprint = activeFingerprint ?: return
        if (activeHost.isEmpty() || fingerprint.isEmpty()) return
        val device = activeDevice ?: loadDevice()
        val c = FileClient(
            applicationContext,
            activeHost,
            activePort,
            activePin,
            fingerprint,
            pairToken = null,
            deviceId = device?.first,
            deviceKey = device?.second
        )
        c.listener = makeFileListener(c)
        fileClient = c
        c.start()
    }

    private fun reopenFileChannel() {
        if (!connected || !filesSupported) return
        val c = fileClient
        fileClient = null
        filesReady = false
        try {
            c?.stop()
        } catch (_: Exception) {
        }
        ensureFileChannel()
    }

    private fun maybeFetchPending() {
        if (!pendingFileFetch) return
        val c = fileClient
        if (c == null) {
            pendingFileFetch = false
            ensureFileChannel()
        } else if (!c.isBusy) {
            pendingFileFetch = false
            reopenFileChannel()
        }
    }

    private fun makeFileListener(c: FileClient): FileClient.Listener =
        object : FileClient.Listener {
            override fun onReady(ready: FileClient.Ready) {
                if (fileClient !== c) return
                filesReady = true
                if (pickAfterReady) {
                    pickAfterReady = false
                    launchFilesPicker()
                } else if (pickFolderAfterReady) {
                    pickFolderAfterReady = false
                    launchFolderPicker()
                }
                // Lote confirmado enquanto o canal estava fechado: envia agora.
                val pendente = pendingSend ?: return
                pendingSend = null
                pendingSendTries = 0
                beginSend(pendente)
            }

            override fun onOffers(
                batch: Long,
                from: String,
                offers: List<FileClient.Offer>
            ) {
                if (fileClient !== c) return
                showOffersDialog(c, batch, offers)
            }

            override fun onProgress(
                sending: Boolean,
                name: String,
                done: Long,
                total: Long
            ) {
                if (fileClient !== c) return
                updateFileProgress(sending, name, done, total)
            }

            override fun onSaved(name: String, size: Long) {
                if (fileClient !== c) return
                filesPanel.visibility = View.VISIBLE
                filesTitle.text = "Salvo: $name"
                filesProgress.progress = 100
                filesInfo.text = "Download/Poltergeist • ${formatSize(size)}"
                savedCount++
                savedBytes += size
                savedLastName = name
                // 100 fotos chegam em rajada: o resumo sai no fim do lote
                // (o timer aqui e' so' uma rede de seguranca).
                ui.removeCallbacks(flushSaved)
                ui.postDelayed(flushSaved, 20_000L)
                touchFileService()
                maybeFetchPending()
            }

            override fun onSent(name: String, size: Long) {
                if (fileClient !== c) return
                sentCount++
                sentBytes += size
                touchFileService()
            }

            override fun onBatchDone(sending: Boolean, ok: Boolean) {
                if (fileClient !== c) return
                if (!sending) {
                    // Fim do lote recebido: um aviso so', com o total salvo.
                    ui.removeCallbacks(flushSaved)
                    flushSavedSummary()
                }
                if (sending && ok) {
                    val n = sentCount
                    val total = sentBytes
                    toast(
                        if (n > 1) "$n arquivos enviados para o PC (${formatSize(total)})"
                        else "Envio concluído"
                    )
                } else if (sending) {
                    // O motivo especifico ja' foi mostrado no onError; aqui
                    // garantimos que o painel nao fique com "Enviando...".
                    filesTitle.text = "Envio não concluído"
                }
                sentCount = 0
                sentBytes = 0
                ui.postDelayed({
                    if (filesPanel.visibility == View.VISIBLE) {
                        hideFilesPanel()
                    }
                }, if (sending && ok) 2500L else 8000L)
                touchFileService()
                maybeFetchPending()
            }

            override fun onError(message: String) {
                if (fileClient !== c) return
                toast(message)
                filesInfo.text = message
                maybeFetchPending()
            }

            override fun onClosed() {
                if (fileClient !== c) return
                filesReady = false
                pickAfterReady = false
                pickFolderAfterReady = false
                fileClient = null
                // Canal caiu no meio: mostra o que ja' chegou e nao deixa o
                // painel preso em "Recebendo...".
                ui.removeCallbacks(flushSaved)
                flushSavedSummary()
                ui.postDelayed({
                    if (fileClient == null && filesPanel.visibility == View.VISIBLE) {
                        hideFilesPanel()
                    }
                }, 5000L)
                // Envio confirmado e canal caiu no meio: tenta reabrir uma vez
                // para nao perder a escolha do usuario.
                val pendente = pendingSend
                if (pendente != null && pendingSendTries < 2) {
                    pendingSendTries++
                    ensureFileChannel()
                    return
                }
                if (pendente != null) {
                    pendingSend = null
                    toast("O PC encerrou o canal de arquivos; tente enviar de novo")
                }
                // Se um aviso de arquivos chegou enquanto o canal estava
                // ocupado, agora e' a hora de reabrir para buscar as ofertas.
                maybeFetchPending()
            }
        }

    private fun stopFiles() {
        ui.removeCallbacks(flushSaved)
        flushSavedSummary()
        filesReady = false
        pickAfterReady = false
        pickFolderAfterReady = false
        pendingFileFetch = false
        pendingSend = null
        pendingSendTries = 0
        sentCount = 0
        sentBytes = 0
        fileClient?.stop()
        fileClient = null
        hideFilesPanel()
        ui.removeCallbacks(stopFileService)
        FileTransferService.stop(this)
    }

    /** Fecha o painel de progresso; uma nova transferencia volta a mostra-lo. */
    private fun hideFilesPanel() {
        filesPanel.visibility = View.GONE
        filesProgress.progress = 0
        filesInfo.text = ""
    }

    private fun pickFiles() = preparePicker(folder = false)

    private fun pickFolder() = preparePicker(folder = true)

    private fun preparePicker(folder: Boolean) {
        if (!connected) {
            toast("Conecte ao PC primeiro")
            return
        }
        if (!filesSupported) {
            toast("Atualize o servidor no PC para transferir arquivos")
            return
        }
        maybeRequestNotifications()
        if (filesReady && fileClient != null) {
            if (folder) launchFolderPicker() else launchFilesPicker()
            return
        }
        if (folder) pickFolderAfterReady = true else pickAfterReady = true
        ensureFileChannel()
        if (fileClient == null) {
            pickAfterReady = false
            pickFolderAfterReady = false
            toast("Canal de arquivos indisponível")
        } else {
            toast("Abrindo canal de arquivos…")
        }
    }

    private fun launchFilesPicker() {
        try {
            val intent = Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
                addCategory(Intent.CATEGORY_OPENABLE)
                type = "*/*"
                putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true)
            }
            @Suppress("DEPRECATION")
            suppressPipBriefly()
            startActivityForResult(intent, REQ_FILES)
        } catch (_: Exception) {
            toast("Nenhum seletor de arquivos disponível")
        }
    }

    private fun launchFolderPicker() {
        try {
            val intent = Intent(Intent.ACTION_OPEN_DOCUMENT_TREE).apply {
                addFlags(
                    Intent.FLAG_GRANT_READ_URI_PERMISSION or
                        Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION
                )
            }
            @Suppress("DEPRECATION")
            suppressPipBriefly()
            startActivityForResult(intent, REQ_FOLDER)
        } catch (_: Exception) {
            toast("Nenhum seletor de pastas disponível")
        }
    }

    private fun maybeRequestNotifications() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
            checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) !=
            PackageManager.PERMISSION_GRANTED
        ) {
            requestPermissions(
                arrayOf(Manifest.permission.POST_NOTIFICATIONS), REQ_NOTIFY
            )
        }
    }

    private fun handlePickedFiles(data: Intent?) {
        if (data == null) return
        val uris = ArrayList<Uri>()
        val clip = data.clipData
        if (clip != null) {
            for (i in 0 until clip.itemCount) {
                clip.getItemAt(i)?.uri?.let { uris.add(it) }
            }
        } else {
            data.data?.let { uris.add(it) }
        }
        if (uris.isEmpty()) {
            toast("Nenhum arquivo selecionado")
            return
        }
        // Metadados do SAF podem ser lentos; resolve fora da thread da UI.
        Thread {
            val picked = FileClient.describeAll(applicationContext, uris)
            ui.post {
                if (isFinishing || isDestroyed) return@post
                if (picked.isEmpty()) {
                    toast("Nenhum arquivo legível")
                } else {
                    showSendConfirm(picked)
                }
            }
        }.start()
    }

    private fun handlePickedFolder(data: Intent?) {
        val tree = data?.data
        if (tree == null) {
            toast("Nenhuma pasta selecionada")
            return
        }
        // Mantem o acesso a arvore se o canal precisar reabrir antes do envio.
        try {
            contentResolver.takePersistableUriPermission(
                tree, Intent.FLAG_GRANT_READ_URI_PERMISSION
            )
        } catch (_: Exception) {
        }
        // Percorrer a arvore pelo SAF pode ser lento; resolve fora da UI.
        Thread {
            val picked = FileClient.describeTree(applicationContext, tree)
            ui.post {
                if (isFinishing || isDestroyed) return@post
                if (picked.isEmpty()) {
                    toast("Pasta vazia ou sem arquivos legíveis")
                } else {
                    showSendConfirm(picked)
                }
            }
        }.start()
    }

    private fun showSendConfirm(picked: List<FileClient.Picked>) {
        if (picked.size > FileClient.MAX_BATCH_FILES) {
            toast(
                "No máximo ${FileClient.MAX_BATCH_FILES} arquivos por vez " +
                    "(${picked.size} escolhidos)"
            )
            return
        }
        val total = picked.sumOf { it.size }
        val raiz = picked.firstOrNull { it.rel.contains('/') }?.rel?.substringBefore('/')
        val titulo = if (raiz != null) {
            "Enviar a pasta \"$raiz\" (${picked.size} arquivos)?"
        } else {
            "Enviar ${picked.size} arquivo(s) para o PC?"
        }
        val linhas = picked.take(10)
            .joinToString("\n") {
                "• ${it.rel.ifBlank { it.name }} (${formatSize(it.size)})"
            }
        val extra = if (picked.size > 10) "\n… e mais ${picked.size - 10}" else ""
        val nota = if (raiz != null) {
            "As subpastas serão mantidas no PC."
        } else {
            "O PC vai pedir confirmação antes de receber."
        }
        AlertDialog.Builder(this)
            .setTitle(titulo)
            .setMessage(
                "$linhas$extra\n\nTotal: ${formatSize(total)}\n\n$nota"
            )
            .setPositiveButton("Enviar") { _, _ -> beginSend(picked) }
            .setNegativeButton("Cancelar", null)
            .show()
    }

    private fun beginSend(picked: List<FileClient.Picked>) {
        val c = fileClient
        if (c == null || !filesReady) {
            // O PC encerra o canal ocioso. Em vez de perder a escolha feita no
            // SAF, reabre o canal e envia assim que o READY chegar.
            if (!connected || !filesSupported) {
                toast("Canal de arquivos indisponível")
                return
            }
            pendingSend = picked
            pendingSendTries = 0
            filesPanel.visibility = View.VISIBLE
            filesTitle.text = "Reconectando ao PC…"
            filesProgress.progress = 0
            filesInfo.text = ""
            FileTransferService.start(this, filesTitle.text.toString())
            touchFileService(200_000L)
            ensureFileChannel()
            if (fileClient == null) {
                pendingSend = null
                toast("Canal de arquivos indisponível")
            }
            return
        }
        filesPanel.visibility = View.VISIBLE
        filesTitle.text = "Enviando ${picked.size} arquivo(s)…"
        filesProgress.progress = 0
        filesInfo.text = ""
        FileTransferService.start(this, filesTitle.text.toString())
        // O PC pode levar ate' 2 min para aceitar; sem progresso nesse meio
        // tempo o servico deixaria de segurar o app em segundo plano.
        touchFileService(200_000L)
        c.sendFiles(picked)
    }

    private fun showOffersDialog(
        c: FileClient,
        batch: Long,
        offers: List<FileClient.Offer>
    ) {
        // Fecha o resumo do lote anterior antes de comecar outro.
        ui.removeCallbacks(flushSaved)
        flushSavedSummary()
        if (isFinishing || isDestroyed) {
            c.answerBatch(batch, false)
            return
        }
        offerDialog?.let { antigo ->
            // So' um dialogo por vez: ofertas antigas nao podem ficar
            // empilhadas atras da nova (o toque cairia no lote errado).
            c.answerBatch(offerDialogBatch, false)
            antigo.dismiss()
            offerDialog = null
        }
        val total = offers.sumOf { it.size }
        val raiz = offers.firstOrNull { it.rel.contains('/') }?.rel?.substringBefore('/')
        val titulo = if (raiz != null) {
            "O PC quer enviar a pasta \"$raiz\" (${offers.size} arquivos)"
        } else {
            "O PC quer enviar ${offers.size} arquivo(s)"
        }
        val linhas = offers.take(10)
            .joinToString("\n") { "• ${it.rel.ifBlank { it.name }} (${formatSize(it.size)})" }
        val extra = if (offers.size > 10) "\n… e mais ${offers.size - 10}" else ""
        val destino = if (raiz != null) {
            "Salvar em Download/Poltergeist/$raiz (com as subpastas)?"
        } else {
            "Salvar em Download/Poltergeist?"
        }
        val dlg = AlertDialog.Builder(this)
            .setTitle(titulo)
            .setMessage(
                "$linhas$extra\n\nTotal: ${formatSize(total)}\n\n" +
                    "$destino\nA oferta expira em 2 minutos."
            )
            .setPositiveButton("Aceitar") { _, _ ->
                offerDialog = null
                maybeRequestNotifications()
                FileTransferService.start(this, "Recebendo ${offers.size} arquivo(s)…")
                touchFileService()
                c.answerBatch(batch, true)
            }
            .setNegativeButton("Recusar") { _, _ ->
                offerDialog = null
                c.answerBatch(batch, false)
                maybeFetchPending()
            }
            .setCancelable(false)
            .create()
        dlg.setOnDismissListener {
            if (offerDialog === dlg) offerDialog = null
        }
        offerDialog = dlg
        offerDialogBatch = batch
        dlg.show()
    }

    /** Um aviso para o lote inteiro (100 fotos nao viram 100 toasts). */
    private fun flushSavedSummary() {
        val n = savedCount
        if (n <= 0) return
        val nome = savedLastName
        val bytes = savedBytes
        savedCount = 0
        savedBytes = 0L
        savedLastName = ""
        if (n == 1) {
            filesTitle.text = "Salvo: $nome"
            filesInfo.text = "Download/Poltergeist • ${formatSize(bytes)}"
            FileTransferService.notifySaved(this, nome, 1)
            toast("Salvo em Download/Poltergeist: $nome")
        } else {
            filesTitle.text = "Salvos: $n arquivos"
            filesInfo.text = "Download/Poltergeist • ${formatSize(bytes)}"
            FileTransferService.notifySaved(this, nome, n)
            toast("$n arquivos salvos em Download/Poltergeist (${formatSize(bytes)})")
        }
    }

    private fun updateFileProgress(
        sending: Boolean,
        name: String,
        done: Long,
        total: Long
    ) {
        val now = SystemClock.elapsedRealtime()
        if (now - lastFileUi < 120 && done < total) return
        lastFileUi = now
        filesPanel.visibility = View.VISIBLE
        filesTitle.text = (if (sending) "Enviando " else "Recebendo ") + name
        val pct = if (total > 0) ((done * 100) / total).toInt() else 0
        filesProgress.progress = pct
        filesInfo.text = "${formatSize(done)} de ${formatSize(total)} ($pct%)"
        FileTransferService.update(
            (if (sending) "Enviando " else "Recebendo ") + "$name ($pct%)"
        )
        touchFileService()
    }

    private fun touchFileService(delayMs: Long = 6000L) {
        ui.removeCallbacks(stopFileService)
        ui.postDelayed(stopFileService, delayMs)
    }

    private fun openDownloads() {
        try {
            suppressPipBriefly()
            startActivity(Intent(DownloadManager.ACTION_VIEW_DOWNLOADS))
        } catch (_: Exception) {
            toast("Não foi possível abrir a pasta Downloads")
        }
    }

    private fun formatSize(bytes: Long): String {
        if (bytes < 1024) return "$bytes B"
        val units = arrayOf("KB", "MB", "GB", "TB")
        var value = bytes.toDouble() / 1024
        var i = 0
        while (value >= 1024 && i < units.size - 1) {
            value /= 1024
            i++
        }
        return String.format(Locale.US, "%.1f %s", value, units[i])
    }

    // ------------------------------------------------------------ rede / Tailscale

    private fun describeNetwork(caps: NetworkCapabilities?): String {
        if (caps == null) return "rede"
        return when {
            caps.hasTransport(NetworkCapabilities.TRANSPORT_VPN) -> "VPN/Tailscale"
            caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) -> "Wi-Fi"
            caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) -> "dados móveis"
            caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET) -> "cabo"
            else -> "rede"
        }
    }

    private fun startNetworkWatch() {
        if (netWatch != null) return
        val cb = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) {
                val caps = try {
                    connectivity.getNetworkCapabilities(network)
                } catch (_: Exception) {
                    null
                }
                val label = describeNetwork(caps)
                ui.post { onNetworkAvailable("$network|$label", label) }
            }

            override fun onCapabilitiesChanged(
                network: Network,
                caps: NetworkCapabilities
            ) {
                // Ligar/desligar o Tailscale (VPN) muda a descricao sem trocar
                // a rede fisica; tambem conta como rede nova.
                val label = describeNetwork(caps)
                ui.post { onNetworkAvailable("$network|$label", label) }
            }
        }
        try {
            connectivity.registerDefaultNetworkCallback(cb, ui)
            netWatch = cb
        } catch (_: Exception) {
            netWatch = null
        }
    }

    private fun stopNetworkWatch() {
        val cb = netWatch ?: return
        netWatch = null
        try {
            connectivity.unregisterNetworkCallback(cb)
        } catch (_: Exception) {
        }
    }

    private fun onNetworkAvailable(key: String, label: String) {
        if (lastNetKey.isEmpty()) {
            lastNetKey = key
            lastNetLabel = label
            return
        }
        if (key == lastNetKey) return
        val antigo = lastNetLabel
        lastNetKey = key
        lastNetLabel = label
        val host = hostInput.text.toString().trim()
        val usb = host.startsWith("127.") || host.equals("localhost", ignoreCase = true)
        val dns = prefs.getString("dns_" + profileKeys[profile], "").orEmpty()
        val peloTailscale = host.startsWith("100.") ||
            (host.contains(".") && !Regex("^[0-9.]+$").matches(host)) ||
            (dns.isNotEmpty() && host.equals(dns, ignoreCase = true))
        val dica = when {
            usb -> "O USB não depende da rede."
            peloTailscale -> "A conexão pelo Tailscale reconecta sozinha."
            label == "Wi-Fi" -> ""
            else -> " Para acessar fora de casa, ligue o Tailscale e use o perfil Fora."
        }
        val msg = buildString {
            append("Nova rede: ")
            append(label)
            if (antigo.isNotEmpty() && antigo != label) append(" (antes: $antigo)")
            append(".")
            if (dica.isNotEmpty()) append(' ').append(dica)
        }
        if (!connected && resumed) connectStatus.text = msg
        if (resumed || connected) toast(msg)
    }

    private fun localNetworkAvailable(): Boolean = try {
        connectivity.allNetworks.any { network ->
            val caps = connectivity.getNetworkCapabilities(network) ?: return@any false
            caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) ||
                caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET)
        }
    } catch (_: Exception) {
        true
    }

    // ------------------------------------------------------------ descoberta

    private fun scanNetwork() {
        if (scanning) return
        if (!localNetworkAvailable()) {
            connectStatus.text =
                "Sem Wi-Fi local: a busca não acha PCs em outra rede. " +
                    "Use o perfil Fora com Tailscale ou o cabo USB."
            return
        }
        scanning = true
        scanBtn.isEnabled = false
        connectStatus.text = "Procurando PCs na rede…"
        Thread {
            val found = Discovery.scan(1600)
            ui.post {
                scanning = false
                scanBtn.isEnabled = true
                when {
                    found.isEmpty() -> connectStatus.text =
                        "Nenhum PC encontrado. Verifique o Wi-Fi ou use USB em 127.0.0.1"

                    found.size == 1 -> {
                        hostInput.setText(found[0].host)
                        portInput.setText(found[0].port.toString())
                        connectStatus.text = "Encontrado: ${found[0].name}"
                        if (found[0].macs.isNotEmpty()) {
                            saveWolMacs(found[0].macs)
                            updateWakeButton()
                        }
                    }

                    else -> showDevicePicker(found)
                }
            }
        }.start()
    }

    private fun showDevicePicker(devices: List<Discovery.Device>) {
        val labels = devices.map { "${it.name}  (${it.host})" }.toTypedArray()
        AlertDialog.Builder(this)
            .setTitle("PCs encontrados")
            .setItems(labels) { _, which ->
                val device = devices[which]
                hostInput.setText(device.host)
                portInput.setText(device.port.toString())
                connectStatus.text = "Selecionado: ${device.name}"
                if (device.macs.isNotEmpty()) {
                    saveWolMacs(device.macs)
                    updateWakeButton()
                }
            }
            .setNegativeButton("Cancelar", null)
            .show()
    }

    // ------------------------------------------------------------ barra de acoes

    /** Abre um dos menus que sobem da barra (Arquivos ou Mais). */
    private fun toggleMenu(menu: View) {
        if (menuOpen === menu) {
            closeMenus()
            return
        }
        // Teclas e menus ocupam o mesmo espaco acima da barra.
        keysPanel.visibility = View.GONE
        keysBtn.setBackgroundResource(R.drawable.bg_btn)
        filesMenu.visibility = View.GONE
        moreMenu.visibility = View.GONE
        menu.visibility = View.VISIBLE
        menuScrim.visibility = View.VISIBLE
        menuOpen = menu
    }

    private fun closeMenus() {
        if (menuOpen == null && menuScrim.visibility != View.VISIBLE) return
        menuOpen = null
        filesMenu.visibility = View.GONE
        moreMenu.visibility = View.GONE
        menuScrim.visibility = View.GONE
    }

    private fun setBarsVisible(visible: Boolean) {
        barsVisible = visible
        closeMenus()
        bottomBar.visibility = if (visible) View.VISIBLE else View.GONE
        showBtn.visibility = if (visible) View.GONE else View.VISIBLE
        if (!visible) keysPanel.visibility = View.GONE
        keysBtn.setBackgroundResource(if (keysPanel.visibility == View.VISIBLE) R.drawable.bg_btn_on else R.drawable.bg_btn)
        if (::macroBar.isInitialized) {
            updateMacroBarOffsets()
            macroBar.post { updateMacroBarOffsets() }
        }
    }

    private fun toggleKeysPanel() {
        val show = keysPanel.visibility != View.VISIBLE
        keysPanel.visibility = if (show) View.VISIBLE else View.GONE
        keysBtn.setBackgroundResource(if (show) R.drawable.bg_btn_on else R.drawable.bg_btn)
    }

    private fun updateModeLabel() {
        modeBtn.text = if (remoteView.mode == RemoteView.MODE_ABS) "Toque" else "Touchpad"
        modeBtn.setBackgroundResource(
            if (remoteView.mode == RemoteView.MODE_ABS) R.drawable.bg_btn else R.drawable.bg_btn_on
        )
    }

    private fun toggleMode() {
        if (touchpadOnly) {
            toast(getString(R.string.touchpad_only_mode_blocked))
            return
        }
        val newMode = if (remoteView.mode == RemoteView.MODE_ABS) {
            RemoteView.MODE_TOUCHPAD
        } else {
            RemoteView.MODE_ABS
        }
        remoteView.mode = newMode
        prefs.edit().putInt("mode", newMode).apply()
        updateModeLabel()
        toast(
            if (newMode == RemoteView.MODE_ABS)
                "Modo toque: o cursor vai direto ao ponto tocado"
            else
                "Modo touchpad: arraste para mover o cursor"
        )
    }

    private fun cycleQuality() {
        presetIndex = (presetIndex + 1) % presets.size
        val preset = presets[presetIndex]
        qualityBtn.text = "Qualidade: ${preset.label}"
        prefs.edit().putInt("preset", presetIndex).apply()
        requestedFps = preset.fps
        updateStatus()
        client?.configure(preset.width, preset.quality, preset.fps, preset.bitrate)
    }

    private fun cycleMonitor() {
        if (monitorCount <= 1) return
        monitorIndex = if (monitorIndex >= monitorCount) 1 else monitorIndex + 1
        client?.selectMonitor(monitorIndex)
        monitorBtn.text = "Monitor $monitorIndex"
    }

    // ------------------------------------------------------------ teclado

    private fun setupKeyboard() {
        kbInput.addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}

            override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {}

            override fun afterTextChanged(s: Editable?) {
                if (syncingText) return
                val text = s?.toString() ?: ""
                if (uacInputBlocked()) {
                    // Sem confirmacao do UAC, o texto fica so' no celular.
                    lastTyped = text
                    return
                }
                if (text.length > lastTyped.length && text.startsWith(lastTyped)) {
                    val added = text.substring(lastTyped.length)
                    if (added.isNotEmpty()) client?.text(added)
                } else if (text.length < lastTyped.length && lastTyped.startsWith(text)) {
                    val removed = lastTyped.length - text.length
                    repeat(removed) { client?.key("backspace", emptyList()) }
                } else if (text != lastTyped) {
                    repeat(lastTyped.length) { client?.key("backspace", emptyList()) }
                    if (text.isNotEmpty()) client?.text(text)
                }
                lastTyped = text

                if (text.length > 60) {
                    syncingText = true
                    kbInput.setText("")
                    syncingText = false
                    lastTyped = ""
                }
            }
        })
    }

    private fun toggleKeyboard() {
        if (!connected) return
        if (keyboardVisible) {
            closeKeyboard()
            return
        }
        kbInput.setText("")
        lastTyped = ""
        kbInput.requestFocus()
        val imm = getSystemService(INPUT_METHOD_SERVICE) as InputMethodManager
        imm.showSoftInput(kbInput, InputMethodManager.SHOW_IMPLICIT)
        keyboardVisible = true
        kbBtn.setBackgroundResource(R.drawable.bg_btn_on)
        refreshMacroBar()
    }

    /**
     * O teclado do sistema pode fechar pelo Voltar/botao do proprio teclado
     * sem passar por toggleKeyboard(); sem isso `keyboardVisible` ficava preso
     * em true e a barra de favoritas continuava escondida. As insets do IME
     * avisam quando ele some de verdade.
     */
    private fun setupImeTracking() {
        ViewCompat.setOnApplyWindowInsetsListener(remoteRoot) { v, insets ->
            val imeVisivel = insets.isVisible(WindowInsetsCompat.Type.ime())
            if (keyboardVisible && !imeVisivel) {
                keyboardVisible = false
                kbBtn.setBackgroundResource(R.drawable.bg_btn)
                refreshMacroBar()
            }
            v.onApplyWindowInsets(insets.toWindowInsets())
            insets
        }
    }

    private fun closeKeyboard() {
        if (!keyboardVisible) return
        val imm = getSystemService(INPUT_METHOD_SERVICE) as InputMethodManager
        imm.hideSoftInputFromWindow(kbInput.windowToken, 0)
        kbInput.clearFocus()
        keyboardVisible = false
        kbBtn.setBackgroundResource(R.drawable.bg_btn)
        refreshMacroBar()
    }

    // ------------------------------------------- barra de macros favoritas

    /**
     * Monta a barra fixa com as macros marcadas com "f" na ordem da lista.
     * Fica visivel mesmo com a barra inferior oculta, mas some no PiP, no
     * modo so' touchpad, com teclado aberto, com gamepad ligado, durante UAC
     * e quando nao ha' favoritas.
     */
    private fun refreshMacroBar() {
        if (!::macroBar.isInitialized) return
        val macros = loadMacros()
        val flags = (0 until macros.length()).map { i ->
            macros.optJSONObject(i)?.optBoolean("f", false) == true
        }
        val indices = MacroFavorites.favoriteIndices(flags)
        val mostrar = remoteRoot.visibility == View.VISIBLE &&
            MacroFavorites.barVisible(
                connected = connected,
                inPip = inPip,
                touchpadOnly = touchpadOnly,
                keyboardVisible = keyboardVisible,
                gamepadOn = gamepadOn,
                uacPromptActive = uacPromptActive,
                favoriteCount = indices.size
            )
        macroRow.removeAllViews()
        if (!mostrar) {
            macroBar.visibility = View.GONE
            updateMacroBarOffsets()
            return
        }
        val bloqueado = MacroFavorites.barBlocked(connected, uacInputBlocked())
        val fonte = try {
            resources.getFont(R.font.pixelify_sans)
        } catch (_: Exception) {
            Typeface.DEFAULT_BOLD
        }
        for (i in indices) {
            val item = macros.optJSONObject(i) ?: continue
            val nome = item.optString("n", "").trim().ifEmpty { getString(R.string.macros) }
            val chip = TextView(this).apply {
                text = nome
                textSize = 12f
                setTypeface(fonte, Typeface.BOLD)
                setTextColor(getColor(if (bloqueado) R.color.muted else R.color.fantasma_forte))
                background = getDrawable(
                    if (bloqueado) R.drawable.bg_btn else R.drawable.bg_macro_chip
                )
                isClickable = true
                isFocusable = true
                gravity = Gravity.CENTER
                maxLines = 1
                ellipsize = TextUtils.TruncateAt.END
                maxWidth = dp(220)
                minHeight = dp(36)
                setPadding(dp(10), 0, dp(12), 0)
                alpha = if (bloqueado) 0.55f else 1f
                // Fantasminha do app como marca da barra (identidade visual).
                val fantasma = getDrawable(R.drawable.fantasma)?.mutate()
                fantasma?.setBounds(0, 0, dp(18), dp(18))
                fantasma?.setTint(getColor(if (bloqueado) R.color.muted else R.color.accent))
                setCompoundDrawablesRelative(fantasma, null, null, null)
                compoundDrawablePadding = dp(5)
                layoutParams = LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.WRAP_CONTENT, dp(36)
                ).apply { marginEnd = dp(4) }
                setOnClickListener { onMacroBarTap(item) }
            }
            macroRow.addView(chip)
        }
        macroBar.visibility = View.VISIBLE
        updateMacroBarOffsets()
        macroBar.post { updateMacroBarOffsets() }
    }

    /** Um toque executa direto; toque duplo acidental nao dispara duas vezes. */
    private fun onMacroBarTap(item: JSONObject) {
        val agora = SystemClock.uptimeMillis()
        if (MacroFavorites.isDuplicateTap(agora, lastMacroTapAt)) return
        lastMacroTapAt = agora
        runMacro(item)
    }

    /**
     * A barra fica logo acima da barra inferior (ou no rodape, se ela estiver
     * oculta) e empurra para cima teclas, menus, cartao de UAC e botao mostrar.
     */
    private fun updateMacroBarOffsets() {
        if (!::macroBar.isInitialized) return
        val barraVisivel = macroBar.visibility == View.VISIBLE
        val extra = if (barraVisivel) MACRO_BAR_TOTAL_DP else 0
        val inferiorVisivel = ::bottomBar.isInitialized && bottomBar.visibility == View.VISIBLE
        val alturaInferior = if (inferiorVisivel) {
            bottomBar.height.takeIf { it > 0 } ?: dp(66)
        } else {
            dp(8)
        }
        (macroBar.layoutParams as? FrameLayout.LayoutParams)?.let { lp ->
            val alvo = if (inferiorVisivel) alturaInferior + dp(2) else dp(8)
            if (lp.bottomMargin != alvo) {
                lp.bottomMargin = alvo
                macroBar.layoutParams = lp
            }
        }
        setBottomMargin(keysPanel, 72 + extra)
        setBottomMargin(filesMenu, 74 + extra)
        setBottomMargin(moreMenu, 74 + extra)
        setBottomMargin(uacPanel, 88 + extra)
        setBottomMargin(uacSecureBackBtn, 88 + extra)
        (showBtn.layoutParams as? FrameLayout.LayoutParams)?.let { lp ->
            val alvo = dp(8) + dp(extra)
            if (lp.bottomMargin != alvo) {
                lp.bottomMargin = alvo
                showBtn.layoutParams = lp
            }
        }
    }

    private fun setBottomMargin(view: View, dpValue: Int) {
        val lp = view.layoutParams as? ViewGroup.MarginLayoutParams ?: return
        val px = dp(dpValue)
        if (lp.bottomMargin != px) {
            lp.bottomMargin = px
            view.layoutParams = lp
        }
    }

    // ------------------------------------------------------------ macros

    private fun loadMacros(): JSONArray {
        return try {
            JSONArray(prefs.getString("macros", "[]") ?: "[]")
        } catch (_: Exception) {
            JSONArray()
        }
    }

    private fun saveMacros(lista: JSONArray) {
        prefs.edit().putString("macros", lista.toString()).apply()
    }

    /** Botao de texto simples dos dialogos (macros e recentes). */
    private fun plainButton(texto: String): TextView {
        val view = TextView(this)
        view.text = texto
        view.textSize = 15f
        view.setPadding(dp(10), dp(10), dp(10), dp(10))
        return view
    }

    private fun showMacrosDialog() {
        macroDialog?.dismiss()
        macroDialog = null
        val macros = loadMacros()
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(18), dp(8), dp(18), dp(8))
        }
        if (macros.length() == 0) {
            box.addView(TextView(this).apply {
                text = getString(R.string.macros_empty)
                textSize = 14f
                setPadding(0, dp(8), 0, dp(8))
            })
        } else {
            for (i in 0 until macros.length()) {
                val item = macros.optJSONObject(i) ?: continue
                val nome = item.optString("n", getString(R.string.macros))
                val linha = LinearLayout(this).apply {
                    orientation = LinearLayout.HORIZONTAL
                    gravity = Gravity.CENTER_VERTICAL
                }
                val favorito = item.optBoolean("f", false)
                val estrela = plainButton(if (favorito) "★" else "☆")
                estrela.textSize = 20f
                estrela.setTextColor(getColor(if (favorito) R.color.accent else R.color.muted))
                estrela.contentDescription = getString(
                    if (favorito) R.string.macro_favorite_remove else R.string.macro_favorite_add
                )
                estrela.setOnClickListener {
                    val lista = loadMacros()
                    val atual = lista.optJSONObject(i) ?: return@setOnClickListener
                    if (atual.optBoolean("f", false)) atual.remove("f") else atual.put("f", true)
                    lista.put(i, atual)
                    saveMacros(lista)
                    refreshMacroBar()
                    showMacrosDialog()
                }
                val executar = plainButton(nome)
                executar.layoutParams = LinearLayout.LayoutParams(
                    0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f
                )
                executar.setOnClickListener { runMacro(item) }
                val editar = plainButton(getString(R.string.macro_edit))
                editar.setOnClickListener { showMacroEditor(macros, i) }
                val excluir = plainButton(getString(R.string.macro_delete))
                excluir.setOnClickListener {
                    val lista = loadMacros()
                    if (i in 0 until lista.length()) lista.remove(i)
                    saveMacros(lista)
                    refreshMacroBar()
                    toast(getString(R.string.macro_deleted))
                    showMacrosDialog()
                }
                linha.addView(estrela)
                linha.addView(executar)
                linha.addView(editar)
                linha.addView(excluir)
                box.addView(linha)
            }
        }
        val rolagem = ScrollView(this).apply { addView(box) }
        macroDialog = AlertDialog.Builder(this)
            .setTitle(getString(R.string.macros))
            .setView(rolagem)
            .setPositiveButton(getString(R.string.macro_new)) { _, _ ->
                showMacroEditor(loadMacros(), -1)
            }
            .setNegativeButton(getString(R.string.macro_close), null)
            .show()
    }

    private fun runMacro(item: JSONObject) {
        val passos = item.optJSONArray("s")
        if (passos == null || passos.length() == 0) return
        val c = client
        if (c == null || !connected) {
            toast("Sem conexão com o PC")
            return
        }
        if (uacInputBlocked()) {
            toast(getString(R.string.macro_blocked))
            return
        }
        c.macro(passos)
    }

    private fun showMacroEditor(macros: JSONArray, index: Int) {
        macroDialog?.dismiss()
        macroDialog = null
        val atual = if (index in 0 until macros.length()) macros.optJSONObject(index) else null
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(18), dp(8), dp(18), dp(8))
        }
        val nome = EditText(this).apply {
            hint = getString(R.string.macro_name)
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_CAP_SENTENCES
            setText(atual?.optString("n", "") ?: "")
        }
        val passos = EditText(this).apply {
            hint = getString(R.string.macro_hint)
            inputType = InputType.TYPE_CLASS_TEXT or
                InputType.TYPE_TEXT_FLAG_MULTI_LINE or
                InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
            gravity = Gravity.TOP
            minLines = 5
            setText(stepsToText(atual?.optJSONArray("s")))
        }
        val favorita = CheckBox(this).apply {
            text = getString(R.string.macro_favorite)
            isChecked = atual?.optBoolean("f", false) == true
            setTextColor(getColor(R.color.text))
            textSize = 14f
            setPadding(0, dp(8), 0, dp(2))
        }
        box.addView(nome)
        box.addView(passos)
        box.addView(favorita)
        macroDialog = AlertDialog.Builder(this)
            .setTitle(if (atual == null) getString(R.string.macro_new) else getString(R.string.macro_edit))
            .setView(box)
            .setPositiveButton(getString(R.string.macro_save)) { _, _ ->
                val lista = loadMacros()
                val titulo = nome.text.toString().trim().take(40)
                val sequencia = parseMacroText(passos.text.toString())
                if (titulo.isEmpty() || sequencia.length() == 0) {
                    toast(getString(R.string.macro_invalid))
                    return@setPositiveButton
                }
                if (sequencia.length() > MACRO_MAX_STEPS) {
                    toast("Máximo de $MACRO_MAX_STEPS passos")
                    return@setPositiveButton
                }
                val novo = JSONObject().put("n", titulo).put("s", sequencia)
                if (favorita.isChecked) novo.put("f", true)
                if (index in 0 until lista.length()) {
                    lista.put(index, novo)
                } else {
                    lista.put(novo)
                }
                saveMacros(lista)
                refreshMacroBar()
                toast(getString(R.string.macro_saved))
                showMacrosDialog()
            }
            .setNegativeButton(android.R.string.cancel) { _, _ ->
                showMacrosDialog()
            }
            .show()
    }

    /**
     * Converte o texto do editor em passos para o PC.
     *
     * Uma linha por passo: `ctrl+shift+esc` (tecla com modificadores),
     * `text: oi` (texto digitado), `wait: 300` (espera em ms) e `#` (comentario).
     */
    private fun parseMacroText(texto: String): JSONArray {
        val passos = JSONArray()
        for (linha in texto.lines()) {
            val l = linha.trim()
            if (l.isEmpty() || l.startsWith("#")) continue
            val minuscula = l.lowercase(Locale.ROOT)
            when {
                minuscula.startsWith("wait:") || minuscula.startsWith("espera:") -> {
                    val ms = minuscula.substringAfter(":").trim().toIntOrNull() ?: continue
                    passos.put(JSONObject().put("delay", ms.coerceIn(10, 1000)))
                }
                minuscula.startsWith("text:") || minuscula.startsWith("texto:") -> {
                    val valor = l.substringAfter(":").trim()
                    if (valor.isNotEmpty()) passos.put(JSONObject().put("kt", valor.take(200)))
                }
                else -> {
                    val partes = l.split("+")
                        .map { it.trim().lowercase(Locale.ROOT) }
                        .filter { it.isNotEmpty() }
                    if (partes.isEmpty()) continue
                    val tecla = partes.last()
                    val mods = partes.dropLast(1).filter { it in MOD_KEYS }
                    passos.put(JSONObject().put("k", tecla).put("mods", JSONArray(mods)))
                }
            }
        }
        return passos
    }

    /** Volta os passos para o texto do editor (ao editar uma macro salva). */
    private fun stepsToText(passos: JSONArray?): String {
        if (passos == null) return ""
        val linhas = mutableListOf<String>()
        for (i in 0 until passos.length()) {
            val passo = passos.optJSONObject(i) ?: continue
            when {
                passo.has("kt") -> linhas.add("text: " + passo.optString("kt"))
                passo.has("delay") -> linhas.add("wait: " + passo.optInt("delay", 100))
                else -> {
                    val mods = passo.optJSONArray("mods")
                    val prefixo = if (mods == null || mods.length() == 0) {
                        ""
                    } else {
                        (0 until mods.length()).joinToString("+") { mods.optString(it) } + "+"
                    }
                    linhas.add(prefixo + passo.optString("k"))
                }
            }
        }
        return linhas.joinToString("\n")
    }

    // ------------------------------------------------------------ teclas especiais

    private fun buildKeys() {
        keysRow.removeAllViews()
        modButtons.clear()

        for ((label, key) in listOf("Ctrl" to "ctrl", "Alt" to "alt", "Shift" to "shift")) {
            val button = keyButton(label, key, true)
            modButtons[key] = button
            keysRow.addView(button)
        }

        val keys = listOf(
            "Esc" to "esc",
            "Tab" to "tab",
            "⏎" to "enter",
            "⌫" to "backspace",
            "Del" to "delete",
            "Win" to "win",
            "PrtSc" to "printscreen",
            "Space" to "space",
            "←" to "left",
            "↑" to "up",
            "↓" to "down",
            "→" to "right",
            "F1" to "f1",
            "F2" to "f2",
            "F3" to "f3",
            "F4" to "f4",
            "F5" to "f5",
            "F6" to "f6",
            "F7" to "f7",
            "F8" to "f8",
            "F9" to "f9",
            "F10" to "f10",
            "F11" to "f11",
            "F12" to "f12"
        )
        for ((label, key) in keys) {
            keysRow.addView(keyButton(label, key, false))
        }
    }

    private fun keyButton(label: String, key: String, isModifier: Boolean): TextView {
        val view = TextView(this, null, 0, R.style.RemoteButton)
        view.text = label
        view.setPadding(dp(10), 0, dp(10), 0)
        val params = LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, dp(40))
        params.marginStart = dp(3)
        params.marginEnd = dp(3)
        params.topMargin = dp(3)
        params.bottomMargin = dp(3)
        view.layoutParams = params
        view.setOnClickListener { onSpecialKey(key, isModifier) }
        return view
    }

    private fun onSpecialKey(key: String, isModifier: Boolean) {
        if (isModifier) {
            if (!sticky.add(key)) sticky.remove(key)
            refreshModifiers()
            return
        }
        if (uacInputBlocked()) {
            sticky.clear()
            refreshModifiers()
            return
        }
        client?.key(key, sticky.toList())
        sticky.clear()
        refreshModifiers()
    }

    private fun refreshModifiers() {
        for ((key, view) in modButtons) {
            view.setBackgroundResource(
                if (key in sticky) R.drawable.bg_btn_on else R.drawable.bg_btn
            )
        }
    }

    // ------------------------------------------------------------ mira (Fase 2)

    private fun applyForegroundRect(rect: FloatArray) {
        if (rect.size < 4) return
        val x = rect[0]
        val y = rect[1]
        val w = rect[2]
        val h = rect[3]
        // Ignora retangulo invalido/absurdo vindo de servidor antigo ou corrompido.
        if (!(x.isFinite() && y.isFinite() && w.isFinite() && h.isFinite())) return
        val cx = x.coerceIn(0f, 1f)
        val cy = y.coerceIn(0f, 1f)
        val cw = w.coerceAtMost(1f - cx)
        val ch = h.coerceAtMost(1f - cy)
        if (cw < 0.02f || ch < 0.02f) return
        fgRect = floatArrayOf(cx, cy, cw, ch)
    }

    /**
     * Mira do gamepad: direcao (ux, uy) unitaria no espaco da tela do celular.
     * O cursor vai para centro da janela do jogo + direcao x distancia
     * (fracao da altura da janela), usando o `m` absoluto ja' coalescido.
     */
    private fun aimAt(ux: Float, uy: Float) {
        if (uacInputBlocked()) return
        val c = client ?: return
        val fg = fgRect
        val fw = fg[2]
        val fh = fg[3]
        if (fw <= 0.02f || fh <= 0.02f) return
        // Mesma proporcao da captura para a direcao nao "esticar" no eixo x.
        val aspect = if (videoWidth > 0 && videoHeight > 0) {
            videoHeight.toFloat() / videoWidth
        } else {
            9f / 16f
        }
        val dist = gamepadView.profile.aimDistance.coerceIn(0.10f, 0.45f)
        val r = dist * fh
        val cx = fg[0] + fw / 2f
        val cy = fg[1] + fh / 2f
        val nx = (cx + ux * r * aspect).coerceIn(fg[0] + 0.005f, fg[0] + fw - 0.005f)
        val ny = (cy + uy * r).coerceIn(fg[1] + 0.005f, fg[1] + fh - 0.005f)
        c.moveAbs(nx.coerceIn(0f, 1f), ny.coerceIn(0f, 1f))
    }

    // ------------------------------------------------------------ RemoteView.Listener

    override fun onMoveAbs(nx: Float, ny: Float) {
        if (uacInputBlocked()) return
        client?.moveAbs(nx, ny)
    }

    override fun onMoveRel(dx: Float, dy: Float) {
        if (uacInputBlocked()) return
        client?.moveRel(dx, dy)
    }

    override fun onButton(btn: String, down: Boolean) {
        if (uacInputBlocked()) return
        client?.button(btn, down)
    }

    override fun onClick(btn: String, count: Int) {
        if (uacInputBlocked()) return
        client?.click(btn, count)
    }

    override fun onScroll(dy: Float, dx: Float) {
        if (uacInputBlocked()) return
        client?.scroll(dy, dx)
    }

    // ------------------------------------------------ area de transferencia

    /** Texto puro copiado no celular (null se nao houver texto). */
    private fun clipboardText(): String? {
        val clip = try {
            clipboardManager.primaryClip
        } catch (_: Exception) {
            null
        } ?: return null
        val desc = clip.description ?: return null
        if (!desc.hasMimeType(ClipDescription.MIMETYPE_TEXT_PLAIN)) return null
        val texto = clip.getItemAt(0)?.text?.toString() ?: return null
        return texto.ifEmpty { null }
    }

    /** Aplica no celular o texto que veio do PC (0x1A). */
    private fun applyClipboardFromPc(texto: String) {
        lastClipApplied = texto
        val ok = try {
            clipboardManager.setPrimaryClip(ClipData.newPlainText("Poltergeist", texto))
            true
        } catch (_: Exception) {
            false
        }
        if (!ok) {
            toast("Não foi possível copiar no celular")
            return
        }
        clipStatus?.text = "Recebido do PC: ${previewClip(texto)}"
        if (clipDialog?.isShowing != true && Build.VERSION.SDK_INT < 33) {
            toast("Texto copiado do PC")
        }
    }

    private fun previewClip(texto: String): String {
        val linha = texto.replace("\r", "").replace("\n", " ").trim()
        return if (linha.length > 60) linha.take(60) + "…" else linha
    }

    /**
     * Envia o texto do celular para o PC. No automatico, ignora o que veio do
     * proprio PC (anti-eco) e o que ja' estava copiado antes de conectar.
     */
    private fun sendClipboardFromPhone(manual: Boolean) {
        if (!connected || !clipSupported) {
            if (manual) toast("Este PC não tem área de transferência")
            return
        }
        if (!manual && !clipAuto) return
        val texto = clipboardText()
        if (texto == null) {
            if (manual) toast("Nenhum texto copiado no celular")
            return
        }
        if (!manual && (texto == lastClipSent || texto == lastClipApplied)) return
        if (client?.sendClipboard(texto) != true) return
        lastClipSent = texto
        if (manual) {
            clipStatus?.text = "Enviado para o PC: ${previewClip(texto)}"
            if (clipDialog?.isShowing != true) toast("Texto enviado para o PC")
        }
    }

    /** Nao despeja no PC o texto que ja' estava copiado ao conectar. */
    private fun resetClipBaseline() {
        lastClipApplied = ""
        lastClipSent = clipboardText().orEmpty()
    }

    // ------------------------------------------------------------- som do PC

    /** Liga/desliga o som do PC nesta sessao (desligado por padrao). */
    /** Liga/desliga o perfil "Latencia minima" do encoder do PC. */
    private fun toggleLowLatency() {
        lowLatency = !lowLatency
        prefs.edit().putBoolean("low_latency", lowLatency).apply()
        latencyBtn.text = getString(
            if (lowLatency) R.string.latency_min_on else R.string.latency_min_off
        )
        client?.applyLowLatency(lowLatency)
    }

    /** Liga/desliga o monitor fisico do PC sem interromper o video. */
    private fun togglePcMonitor() {
        if (!connected) return
        val off = !pcMonitorOff
        client?.setDisplay(off)
        pcMonitorOff = off
        displayBtn.text = getString(if (off) R.string.display_on else R.string.display_off)
    }

    private fun resetPcMonitor() {
        pcMonitorOff = false
        if (::displayBtn.isInitialized) {
            displayBtn.text = getString(R.string.display_off)
        }
    }

    private fun toggleAudio() {
        if (!audioSupported) {
            toast(
                getString(
                    if (audioLegacyServer) R.string.audio_older_server_hint
                    else R.string.audio_unavailable
                )
            )
            return
        }
        val c = client ?: return
        if (audioOn || audioStarting) {
            c.setAudio(false)
            audioOn = false
            audioStarting = false
            audioHandler.removeCallbacks(audioTimeout)
            updateAudioLabel()
            return
        }
        audioStarting = true
        updateAudioLabel()
        c.setAudio(true)
        // Servidor antigo ignora o pedido: nao deixa o botao preso em "ligando".
        audioHandler.removeCallbacks(audioTimeout)
        audioHandler.postDelayed(audioTimeout, 5000)
    }

    private fun updateAudioLabel() {
        audioBtn.text = when {
            !audioSupported && audioLegacyServer -> getString(R.string.audio_older_server)
            !audioSupported -> getString(R.string.audio_off)
            audioOn -> getString(R.string.audio_on)
            audioStarting -> getString(R.string.audio_starting)
            else -> getString(R.string.audio_off)
        }
        audioBtn.alpha = if (audioSupported) 1f else 0.45f
        if (::audioPill.isInitialized) {
            // Fase 1: no modo so' touchpad o botao fica visivel na tela para
            // desligar o som do PC (que continua opt-in) sem abrir o menu.
            audioPill.visibility = if (touchpadOnly) View.VISIBLE else View.GONE
            audioPill.text = when {
                audioOn -> getString(R.string.audio_pill_on)
                audioStarting -> getString(R.string.audio_starting)
                else -> getString(R.string.audio_pill_off)
            }
            audioPill.alpha = if (audioSupported) 1f else 0.45f
        }
    }

    private val audioHandler = Handler(Looper.getMainLooper())
    private val audioTimeout = Runnable {
        if (audioStarting && !audioOn) {
            audioStarting = false
            updateAudioLabel()
            toast(
                getString(
                    if (audioLegacyServer) R.string.audio_older_server_hint
                    else R.string.audio_unavailable
                )
            )
        }
    }

    private fun showClipboardDialog() {
        if (!connected) {
            toast("Conecte-se primeiro")
            return
        }
        if (!clipSupported) {
            toast("Este PC não tem suporte a área de transferência")
            return
        }
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(22), dp(6), dp(22), 0)
        }
        val ajuda = TextView(this).apply {
            text = "Copie no PC ou no celular: o texto vai para o outro lado. " +
                "Só texto, até 16 KB."
            textSize = 13f
            setTextColor(getColor(R.color.muted))
        }
        val toggle = Switch(this).apply {
            text = "Sincronizar automaticamente (PC ↔ celular)"
            isChecked = clipAuto
            setTextColor(getColor(R.color.text))
            setPadding(0, dp(10), 0, dp(6))
        }
        val status = TextView(this).apply {
            text = ""
            textSize = 12f
            setTextColor(getColor(R.color.accent))
            setPadding(0, 0, 0, dp(6))
        }
        clipStatus = status
        toggle.setOnCheckedChangeListener { _, on ->
            clipAuto = on
            prefs.edit().putBoolean("clip_auto", on).apply()
            client?.applyClipAuto(on)
            // Ao religar, nao manda de volta o que ja' esta' no celular.
            if (on) lastClipSent = clipboardText().orEmpty()
        }
        box.addView(ajuda)
        box.addView(toggle)
        box.addView(status)
        box.addView(
            dialogAction("Enviar texto do celular") { sendClipboardFromPhone(true) }
        )
        box.addView(
            dialogAction("Pegar texto do PC") { client?.pullClipboard() }
        )
        clipDialog = AlertDialog.Builder(this)
            .setTitle("Área de transferência")
            .setView(box)
            .setPositiveButton("Fechar", null)
            .setOnDismissListener {
                clipStatus = null
                clipDialog = null
            }
            .show()
    }

    // ------------------------------------------------------------ util

    /** Botao largo dos dialogos no visual do app (sem o cinza padrao). */
    private fun dialogAction(label: String, onClick: () -> Unit): TextView {
        val row = TextView(this).apply {
            text = label
            textSize = 14f
            gravity = Gravity.CENTER
            setTextColor(getColor(R.color.text))
            setTypeface(typeface, Typeface.BOLD)
            background = getDrawable(R.drawable.bg_btn)
            isClickable = true
            isFocusable = true
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, dp(46)
            ).apply { topMargin = dp(8) }
            setOnClickListener { onClick() }
        }
        return row
    }

    /** Todos os avisos do app usam a bolha tematica (nada de Toast branco do sistema). */
    private fun toast(message: String) {
        mostrarAviso(message)
    }

    private fun dp(value: Int): Int = (value * resources.displayMetrics.density).toInt()
}
