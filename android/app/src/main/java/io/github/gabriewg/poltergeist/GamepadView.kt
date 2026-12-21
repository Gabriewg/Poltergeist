// SPDX-License-Identifier: AGPL-3.0-or-later
package io.github.gabriewg.poltergeist

import android.app.AlertDialog
import android.content.Context
import android.content.res.ColorStateList
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.DashPathEffect
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RectF
import android.graphics.Typeface
import android.os.SystemClock
import android.text.InputType
import android.util.AttributeSet
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.widget.ArrayAdapter
import android.widget.CheckBox
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.RadioButton
import android.widget.RadioGroup
import android.widget.ScrollView
import android.widget.SeekBar
import android.widget.Spinner
import android.widget.TextView
import kotlin.math.abs
import kotlin.math.atan2
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

/**
 * Gamepad de toque desenhado por cima do video remoto (Fases 1-3).
 *
 * - Nao usa biblioteca nova: Canvas + MotionEvent nativo.
 * - So' consome os toques dentro dos controles; o resto continua indo para o
 *   RemoteView (mouse/toque remoto).
 * - Cada dedo e' independente (multitouch): andar, atacar e dar dash juntos.
 * - Soltar o dedo, sair do botao, esconder o controle, minimizar o app ou cair
 *   a conexao solta tudo o que estava pressionado (sem tecla presa no PC).
 * - Fase 3: editor no proprio overlay. O botao de ajustes (ao lado do de
 *   esconder) ou um toque longo na pilula "Controle" abre o modo de edicao:
 *   arrastar move, a alca + redimensiona, tocar abre nome/acao/tecla/ocultar,
 *   e "Ajustes" cuida de transparencia, distancia da mira e restaurar padrao.
 *   "Salvar" grava no mesmo JSON do perfil do jogo, no aparelho.
 * - Visual discreto do Poltergeist: paineis translucidos, azul e fantasminha.
 */
class GamepadView @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null
) : View(context, attrs) {

    /** Recebe teclas fisicas do gamepad (o `kh` do protocolo). */
    var keySink: ((String, Boolean) -> Unit)? = null

    /** Recebe botoes do mouse segurados pelo gamepad (`b`). */
    var buttonSink: ((String, Boolean) -> Unit)? = null

    /**
     * Mira (Fase 2): direcao unitaria (ux, uy) no espaco da tela do celular,
     * calculada arrastando o dedo que segura um botao de mouse (Ataque,
     * Especial). O `MainActivity` transforma em posicao absoluta do cursor.
     */
    var aimSink: ((Float, Float) -> Unit)? = null

    /** Fase 3: chamado quando o usuario toca "Salvar" no editor do overlay. */
    var saveSink: ((GamepadProfile) -> Unit)? = null

    private var currentProfile: GamepadProfile = GamepadStore.hades()

    var profile: GamepadProfile
        get() = currentProfile
        set(value) {
            cancelEditMode()
            releaseAllInputs()
            setProfileInternal(value)
        }

    private class Control(val spec: GamepadButton) {
        var cx = 0f
        var cy = 0f
        var r = 0f
        var hit = 0f
        // Geometria padrao (sem personalizacao): base para mover/redimensionar.
        var defCx = 0f
        var defCy = 0f
        var defR = 0f
        var pressed = false
        var holdArmed = false
        var holdActive = false
        var holdRunnable: Runnable? = null
    }

    private class PointerState(var kind: Int, var control: Control? = null) {
        var ox = 0f
        var oy = 0f
    }

    private val controls = ArrayList<Control>()

    // Contagem por tecla/botao: dois controles podem usar a mesma tecla sem
    // um soltar por engano o outro.
    private val keyCounts = LinkedHashMap<String, Int>()
    private val buttonCounts = LinkedHashMap<String, Int>()
    private val stickKeys = LinkedHashSet<String>()
    private val pointers = HashMap<Int, PointerState>()

    private var stickPointerId = -1
    private var stickDir = -1
    private var knobX = 0f
    private var knobY = 0f
    private var stickCx = 0f
    private var stickCy = 0f
    private var stickR = 0f
    private var stickDefaultR = 0f
    private var knobR = 0f
    private var knobMax = 0f
    private var hideCx = 0f
    private var hideCy = 0f
    private var hideR = 0f
    private var hidePressed = false
    private var editCx = 0f
    private var editCy = 0f
    private var editR = 0f
    private var editPressed = false
    private var unit = 1f
    private val collapsedRect = RectF()
    private var collapsedDownAt = 0L

    // Mira (Fase 2): anel discreto no ponto onde o dedo comecou o arrasto.
    private var aimPointerId = -1
    private var aimActive = false
    private var aimOx = 0f
    private var aimOy = 0f
    private var aimKnobX = 0f
    private var aimKnobY = 0f

    private var collapsed = false

    // Editor (Fase 3): rascunho do perfil, selecao e arrasto/alca.
    private var editing = false
    private var draft: GamepadProfile? = null
    private var editOriginal: GamepadProfile? = null
    private var editSelId: String? = null
    private var editPointerId = -1
    private var editDragKind = EDIT_NONE
    private var editGrabDx = 0f
    private var editGrabDy = 0f
    private var editDownX = 0f
    private var editDownY = 0f
    private var editMoved = false
    private var editBarPressed = -1
    private var editResizeStartDist = 1f
    private var editResizeBaseScale = 1f
    private val editBarRect = RectF()
    private val editCancelRect = RectF()
    private val editSettingsRect = RectF()
    private val editSaveRect = RectF()

    private val fillPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.FILL
    }
    private val strokePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeCap = Paint.Cap.ROUND
    }
    private val textPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        textAlign = Paint.Align.CENTER
        typeface = try {
            resources.getFont(R.font.pixelify_sans)
        } catch (_: Exception) {
            Typeface.create(Typeface.MONOSPACE, Typeface.BOLD)
        }
    }
    private val ghostPath = Path()
    private val dashEffect = DashPathEffect(floatArrayOf(10f, 8f), 0f)

    init {
        isClickable = false
        isFocusable = false
        importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_NO
        rebuildControls()
    }

    private fun rebuildControls() {
        controls.clear()
        for (b in profile.buttons) controls.add(Control(b))
    }

    private fun setProfileInternal(p: GamepadProfile) {
        currentProfile = p
        rebuildControls()
        if (width > 0 && height > 0) computeGeometry(width, height)
        invalidate()
    }

    // ------------------------------------------------------------ seguranca

    /**
     * Solta tudo agora: teclas, botoes do mouse e dedos capturados. Chamado
     * pelo proprio view (esconder, cancelar, sair do botao) e pela Activity
     * (pausa, desconexao, falha).
     */
    fun releaseAllInputs() {
        for (c in controls) releaseControl(c, allowTap = false)
        for (k in keyCounts.keys.toList()) {
            if (keyCounts.remove(k) != null) keySink?.invoke(k, false)
        }
        for (b in buttonCounts.keys.toList()) {
            if (buttonCounts.remove(b) != null) buttonSink?.invoke(b, false)
        }
        stickKeys.clear()
        pointers.clear()
        stickPointerId = -1
        stickDir = -1
        knobX = 0f
        knobY = 0f
        hidePressed = false
        editPressed = false
        collapsedDownAt = 0L
        // A mira nao tem tecla para soltar: o cursor fica onde estava; so' o
        // arrasto e o anel somem.
        aimPointerId = -1
        aimActive = false
        invalidate()
    }

    /** Nova sessao: controles visiveis de novo, editor cancelado e nada pressionado. */
    fun resetUi() {
        cancelEditMode()
        releaseAllInputs()
        collapsed = false
        invalidate()
    }

    override fun onDetachedFromWindow() {
        cancelEditMode()
        releaseAllInputs()
        super.onDetachedFromWindow()
    }

    // ------------------------------------------------------------ editor (Fase 3)

    /** Abre o modo de edicao no overlay (sem enviar nenhuma entrada ao PC). */
    fun enterEditMode() {
        if (editing) return
        releaseAllInputs()
        editOriginal = currentProfile
        draft = currentProfile
        editing = true
        collapsed = false
        editSelId = null
        editDragKind = EDIT_NONE
        editPointerId = -1
        editBarPressed = -1
        setProfileInternal(currentProfile)
    }

    private fun cancelEditMode() {
        if (!editing) return
        val orig = editOriginal ?: currentProfile
        editing = false
        draft = null
        editOriginal = null
        editSelId = null
        editDragKind = EDIT_NONE
        editPointerId = -1
        editBarPressed = -1
        currentProfile = orig
        rebuildControls()
        if (width > 0 && height > 0) computeGeometry(width, height)
    }

    private fun exitEditMode(save: Boolean) {
        if (!editing) return
        val d = draft
        val orig = editOriginal ?: currentProfile
        editing = false
        draft = null
        editOriginal = null
        editSelId = null
        editDragKind = EDIT_NONE
        editPointerId = -1
        editBarPressed = -1
        val target = if (save && d != null) d else orig
        releaseAllInputs()
        setProfileInternal(target)
        if (save && d != null) saveSink?.invoke(target)
    }

    private fun applyDraft(p: GamepadProfile) {
        draft = p
        setProfileInternal(p)
    }

    private fun selectedControl(): Control? =
        editSelId?.let { id -> controls.firstOrNull { it.spec.id == id } }

    private fun selectedGeometry(): FloatArray? {
        if (editSelId == STICK_ID) return floatArrayOf(stickCx, stickCy, stickR)
        val c = selectedControl() ?: return null
        return floatArrayOf(c.cx, c.cy, c.r)
    }

    private fun handlePos(cx: Float, cy: Float, r: Float): FloatArray {
        val margin = dp(14f)
        val hx = (cx + (r + dp(10f)) * 0.70710678f)
            .coerceIn(margin, max(margin, width - margin))
        val hy = (cy - (r + dp(10f)) * 0.70710678f)
            .coerceIn(margin, max(margin, height - margin))
        return floatArrayOf(hx, hy)
    }

    private fun moveSelectedTo(nx: Float, ny: Float) {
        val d = draft ?: return
        val w = width.toFloat()
        val h = height.toFloat()
        if (w <= 0f || h <= 0f) return
        if (editSelId == STICK_ID) {
            val minX = stickR + dp(4f)
            val maxX = max(minX, w - stickR - dp(4f))
            val minY = stickR + dp(4f)
            val maxY = max(minY, h - stickR - dp(4f))
            val cx = nx.coerceIn(minX, maxX)
            val cy = ny.coerceIn(minY, maxY)
            applyDraft(
                d.copy(
                    stickX = (cx / w).coerceIn(0f, 1f),
                    stickY = (cy / h).coerceIn(0f, 1f)
                )
            )
        } else {
            val c = selectedControl() ?: return
            val minX = c.r + dp(2f)
            val maxX = max(minX, w - c.r - dp(2f))
            val minY = c.r + dp(2f)
            val maxY = max(minY, h - c.r - dp(2f))
            val cx = nx.coerceIn(minX, maxX)
            val cy = ny.coerceIn(minY, maxY)
            val id = c.spec.id
            applyDraft(
                d.copy(
                    buttons = d.buttons.map {
                        if (it.id == id) {
                            it.copy(
                                x = (cx / w).coerceIn(0f, 1f),
                                y = (cy / h).coerceIn(0f, 1f)
                            )
                        } else {
                            it
                        }
                    }
                )
            )
        }
    }

    private fun resizeSelected(x: Float, y: Float) {
        val d = draft ?: return
        val sel = selectedGeometry() ?: return
        val dist = hypot(x - sel[0], y - sel[1])
        val raw = editResizeBaseScale * dist / editResizeStartDist
        if (editSelId == STICK_ID) {
            applyDraft(d.copy(stickScale = raw.coerceIn(0.6f, 1.6f)))
        } else {
            val id = editSelId ?: return
            val s = raw.coerceIn(0.5f, 2.0f)
            applyDraft(d.copy(buttons = d.buttons.map {
                if (it.id == id) it.copy(scale = s) else it
            }))
        }
    }

    // ------------------------------------------------------------ entradas

    private fun keyDown(key: String) {
        if (key.isEmpty()) return
        val n = keyCounts[key] ?: 0
        keyCounts[key] = n + 1
        if (n == 0) keySink?.invoke(key, true)
    }

    private fun keyUp(key: String) {
        if (key.isEmpty()) return
        val n = keyCounts[key] ?: return
        if (n <= 1) {
            keyCounts.remove(key)
            keySink?.invoke(key, false)
        } else {
            keyCounts[key] = n - 1
        }
    }

    private fun mouseDown(btn: String) {
        if (btn.isEmpty()) return
        val n = buttonCounts[btn] ?: 0
        buttonCounts[btn] = n + 1
        if (n == 0) buttonSink?.invoke(btn, true)
    }

    private fun mouseUp(btn: String) {
        if (btn.isEmpty()) return
        val n = buttonCounts[btn] ?: return
        if (n <= 1) {
            buttonCounts.remove(btn)
            buttonSink?.invoke(btn, false)
        } else {
            buttonCounts[btn] = n - 1
        }
    }

    private fun pressControl(c: Control) {
        if (c.pressed) return
        c.pressed = true
        c.holdArmed = false
        c.holdActive = false
        val spec = c.spec
        when (spec.type) {
            "mouse" -> mouseDown(spec.mouse)
            "key" -> keyDown(spec.key)
            "taphold" -> {
                c.holdArmed = true
                val r = Runnable {
                    if (c.pressed && c.holdArmed && isAttachedToWindow) {
                        c.holdArmed = false
                        c.holdActive = true
                        keyDown(spec.holdKey)
                        invalidate()
                    }
                }
                c.holdRunnable = r
                postDelayed(r, spec.holdMs)
            }
        }
        invalidate()
    }

    /**
     * Solta o controle. Em "taphold", soltar antes do tempo manda um toque
     * curto (tecla [key]) somente se [allowTap] for true (dedo ainda no botao).
     * Em cancelamento/esconder/desconexao allowTap=false: nada de toque extra.
     */
    private fun releaseControl(c: Control, allowTap: Boolean) {
        if (!c.pressed) return
        c.pressed = false
        c.holdRunnable?.let { removeCallbacks(it) }
        c.holdRunnable = null
        val spec = c.spec
        when (spec.type) {
            "mouse" -> mouseUp(spec.mouse)
            "key" -> keyUp(spec.key)
            "taphold" -> {
                if (c.holdActive) {
                    c.holdActive = false
                    keyUp(spec.holdKey)
                } else if (c.holdArmed) {
                    c.holdArmed = false
                    if (allowTap && spec.key.isNotEmpty()) {
                        // Pulso curto: tecla Down/Up coladas podem passar batido
                        // em jogos que leem o teclado por frame. O keyUp e' adiado
                        // e o releaseAllInputs ainda solta tudo na hora se preciso.
                        val key = spec.key
                        keyDown(key)
                        postDelayed({ keyUp(key) }, TAP_PULSE_MS)
                    }
                }
            }
        }
        invalidate()
    }

    // ------------------------------------------------------------ geometria

    override fun onSizeChanged(w: Int, h: Int, oldw: Int, oldh: Int) {
        super.onSizeChanged(w, h, oldw, oldh)
        computeGeometry(w, h)
    }

    private fun computeGeometry(w: Int, h: Int) {
        if (w <= 0 || h <= 0) return
        val density = resources.displayMetrics.density
        // Referencia: 411dp de altura em paisagem (tela de celular comum).
        val s = ((h / density) / 411f).coerceIn(0.70f, 1.25f)
        unit = s * density
        fun u(v: Float) = v * unit
        // A barra inferior do app ocupa ~68dp: os controles ficam acima dela.
        val barTop = h - max(u(76f), 72f * density)
        val belowTopBar = max(u(88f), 62f * density)
        val p = profile

        // Analogo: posicao/tamanho personalizados (Fase 3) ou padrao.
        val defStickCx = u(102f)
        val defStickCy = barTop - u(82f)
        val defStickR = u(82f)
        stickDefaultR = defStickR
        val stickScale = p.stickScale.coerceIn(0.6f, 1.6f)
        stickR = defStickR * stickScale
        val customStick = p.stickX != null && p.stickY != null
        var scx = if (customStick) p.stickX!! * w else defStickCx
        var scy = if (customStick) p.stickY!! * h else defStickCy
        val stickMinX = stickR + u(4f)
        val stickMaxX = max(stickMinX, w - stickR - u(4f))
        val stickMinY = stickR + u(4f)
        val stickMaxY = max(stickMinY, h - stickR - u(4f))
        scx = scx.coerceIn(stickMinX, stickMaxX)
        scy = scy.coerceIn(stickMinY, stickMaxY)
        stickCx = scx
        stickCy = scy
        knobR = defStickR * 34f / 82f * stickScale
        knobMax = defStickR * 54f / 82f * stickScale

        hideCx = u(36f)
        hideCy = u(36f)
        hideR = u(20f)
        editCx = u(98f)
        editCy = u(36f)
        editR = u(20f)
        collapsedRect.set(u(10f), u(14f), u(124f), u(52f))

        for (c in controls) {
            val defCx: Float
            val defCy: Float
            val defR: Float
            when (c.spec.id) {
                "attack" -> {
                    defCx = w - u(86f); defCy = barTop - u(46f); defR = u(46f)
                }
                "dash" -> {
                    defCx = w - u(190f); defCy = barTop - u(50f); defR = u(31f)
                }
                "special" -> {
                    defCx = w - u(182f); defCy = barTop - u(124f); defR = u(36f)
                }
                "cast" -> {
                    defCx = w - u(272f); defCy = barTop - u(74f); defR = u(31f)
                }
                "interact" -> {
                    defCx = w - u(272f); defCy = barTop - u(154f); defR = u(25f)
                }
                "invoke" -> {
                    defCx = w - u(356f); defCy = barTop - u(98f); defR = u(25f)
                }
                "call" -> {
                    defCx = w - u(92f); defCy = barTop - u(156f); defR = u(29f)
                }
                "pause" -> {
                    defCx = w - u(42f); defCy = belowTopBar; defR = u(24f)
                }
                else -> {
                    defCx = w - u(130f); defCy = barTop - u(230f); defR = u(26f)
                }
            }
            c.defCx = defCx
            c.defCy = defCy
            c.defR = defR
            val scale = c.spec.scale.coerceIn(0.5f, 2.0f)
            c.r = defR * scale
            val custom = c.spec.x != null && c.spec.y != null
            var cx = if (custom) c.spec.x!! * w else defCx
            var cy = if (custom) c.spec.y!! * h else defCy
            val minX = c.r + u(2f)
            val maxX = max(minX, w - c.r - u(2f))
            val minY = c.r + u(2f)
            val maxY = max(minY, h - c.r - u(2f))
            cx = cx.coerceIn(minX, maxX)
            cy = cy.coerceIn(minY, maxY)
            c.cx = cx
            c.cy = cy
            c.hit = c.r + u(6f)
        }

        // Barra do editor (Fase 3): abaixo da barra superior do app.
        val barH = u(42f)
        val barW = min(w - u(32f), u(440f))
        val barLeft = (w - barW) / 2f
        val barTopEdit = max(u(64f), 58f * density)
        editBarRect.set(barLeft, barTopEdit, barLeft + barW, barTopEdit + barH)
        val third = barW / 3f
        editCancelRect.set(barLeft, barTopEdit, barLeft + third, barTopEdit + barH)
        editSettingsRect.set(barLeft + third, barTopEdit, barLeft + 2f * third, barTopEdit + barH)
        editSaveRect.set(barLeft + 2f * third, barTopEdit, barLeft + barW, barTopEdit + barH)

        // Se o layout mudou depois de um toque, nenhum dedo fica preso.
        if (pointers.isNotEmpty()) releaseAllInputs()
    }

    private fun hitControl(x: Float, y: Float, includeHidden: Boolean = false): Control? {
        for (c in controls) {
            if (c.r <= 0f) continue
            if (c.spec.hidden && !includeHidden) continue
            if (hypot(x - c.cx, y - c.cy) <= c.hit) return c
        }
        return null
    }

    private fun hitHide(x: Float, y: Float): Boolean =
        hypot(x - hideCx, y - hideCy) <= hideR + unit * 8f

    private fun hitEdit(x: Float, y: Float): Boolean =
        hypot(x - editCx, y - editCy) <= editR + unit * 8f

    private fun hitCollapsed(x: Float, y: Float): Boolean {
        val m = unit * 8f
        return x >= collapsedRect.left - m && x <= collapsedRect.right + m &&
            y >= collapsedRect.top - m && y <= collapsedRect.bottom + m
    }

    // ------------------------------------------------------------ toque

    override fun onTouchEvent(e: MotionEvent): Boolean {
        if (editing) return handleEditTouch(e)
        when (e.actionMasked) {
            MotionEvent.ACTION_DOWN -> return handleDown(e, e.actionIndex)
            MotionEvent.ACTION_POINTER_DOWN -> {
                handleDown(e, e.actionIndex)
                return true
            }
            MotionEvent.ACTION_MOVE -> return handleMove(e)
            MotionEvent.ACTION_UP, MotionEvent.ACTION_POINTER_UP -> {
                handleUp(e, e.actionIndex)
                return true
            }
            MotionEvent.ACTION_CANCEL -> {
                releaseAllInputs()
                return true
            }
        }
        return super.onTouchEvent(e)
    }

    private fun handleDown(e: MotionEvent, index: Int): Boolean {
        val id = e.getPointerId(index)
        val x = e.getX(index)
        val y = e.getY(index)
        if (collapsed) {
            if (e.actionMasked == MotionEvent.ACTION_DOWN && hitCollapsed(x, y)) {
                pointers[id] = PointerState(KIND_HIDE)
                hidePressed = true
                collapsedDownAt = SystemClock.uptimeMillis()
                invalidate()
                return true
            }
            return e.actionMasked != MotionEvent.ACTION_DOWN
        }
        val c = hitControl(x, y)
        if (c != null) {
            if (!c.pressed) {
                val st = PointerState(KIND_BUTTON, c)
                st.ox = x
                st.oy = y
                pointers[id] = st
                pressControl(c)
            }
            return true
        }
        if (hitHide(x, y)) {
            pointers[id] = PointerState(KIND_HIDE)
            hidePressed = true
            invalidate()
            return true
        }
        if (hitEdit(x, y)) {
            pointers[id] = PointerState(KIND_EDIT)
            editPressed = true
            invalidate()
            return true
        }
        if (stickPointerId < 0 && hypot(x - stickCx, y - stickCy) <= stickR * 1.18f) {
            stickPointerId = id
            pointers[id] = PointerState(KIND_STICK)
            updateStick(x, y)
            return true
        }
        return e.actionMasked != MotionEvent.ACTION_DOWN
    }

    private fun handleMove(e: MotionEvent): Boolean {
        for (i in 0 until e.pointerCount) {
            val id = e.getPointerId(i)
            val st = pointers[id] ?: continue
            val x = e.getX(i)
            val y = e.getY(i)
            when (st.kind) {
                KIND_STICK -> if (id == stickPointerId) updateStick(x, y)
                KIND_BUTTON -> {
                    val c = st.control ?: continue
                    if (c.pressed && c.spec.type == "mouse") {
                        // Mira (Fase 2): arrastar o dedo que segura Ataque/Especial
                        // vira a mira. O botao continua pressionado enquanto o dedo
                        // estiver na tela (solta ao levantar, esconder ou cair).
                        val dx = x - st.ox
                        val dy = y - st.oy
                        val dist = hypot(dx, dy)
                        if (dist >= dp(AIM_DEAD_DP)) {
                            if (aimPointerId != id) {
                                aimPointerId = id
                                aimOx = st.ox
                                aimOy = st.oy
                                aimActive = true
                            }
                            val ux = dx / dist
                            val uy = dy / dist
                            val k = min(dist, dp(AIM_KNOB_DP))
                            aimKnobX = aimOx + ux * k
                            aimKnobY = aimOy + uy * k
                            aimSink?.invoke(ux, uy)
                            invalidate()
                        }
                    } else if (c.pressed && hypot(x - c.cx, y - c.cy) > c.hit) {
                        // Dedo saiu do botao: solta na hora (sem esperar levantar).
                        releaseControl(c, allowTap = false)
                        st.kind = KIND_NONE
                        st.control = null
                    }
                }
                KIND_HIDE -> {
                    val inside = if (collapsed) hitCollapsed(x, y) else hitHide(x, y)
                    if (inside != hidePressed) {
                        hidePressed = inside
                        invalidate()
                    }
                }
                KIND_EDIT -> {
                    val inside = hitEdit(x, y)
                    if (inside != editPressed) {
                        editPressed = inside
                        invalidate()
                    }
                }
            }
        }
        return true
    }

    private fun handleUp(e: MotionEvent, index: Int) {
        val id = e.getPointerId(index)
        val st = pointers.remove(id) ?: return
        val x = e.getX(index)
        val y = e.getY(index)
        when (st.kind) {
            KIND_STICK -> if (id == stickPointerId) resetStick()
            KIND_BUTTON -> {
                val c = st.control ?: return
                val inside = hypot(x - c.cx, y - c.cy) <= c.hit
                releaseControl(c, allowTap = inside)
                if (id == aimPointerId) {
                    // Fim do arrasto: a mira fica na ultima direcao (o cursor
                    // continua onde foi deixado); so' o anel some.
                    aimPointerId = -1
                    aimActive = false
                    invalidate()
                }
            }
            KIND_HIDE -> {
                val inside = if (collapsed) hitCollapsed(x, y) else hitHide(x, y)
                hidePressed = false
                if (inside) {
                    if (collapsed) {
                        if (SystemClock.uptimeMillis() - collapsedDownAt >= LONG_PRESS_MS) {
                            // Toque longo na pilula: abre o editor (Fase 3).
                            enterEditMode()
                        } else {
                            collapsed = false
                            invalidate()
                            performClick()
                        }
                    } else {
                        // Esconde o controle: nada pode ficar pressionado no PC.
                        releaseAllInputs()
                        collapsed = true
                        invalidate()
                        performClick()
                    }
                } else {
                    invalidate()
                }
            }
            KIND_EDIT -> {
                val inside = hitEdit(x, y)
                editPressed = false
                if (inside) {
                    enterEditMode()
                } else {
                    invalidate()
                }
            }
        }
    }

    override fun performClick(): Boolean = super.performClick()

    // ------------------------------------------------------------ toque no editor

    private fun handleEditTouch(e: MotionEvent): Boolean {
        when (e.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                val x = e.getX(e.actionIndex)
                val y = e.getY(e.actionIndex)
                editPointerId = e.getPointerId(e.actionIndex)
                editMoved = false
                editDownX = x
                editDownY = y
                if (editBarRect.contains(x, y)) {
                    editDragKind = EDIT_BAR
                    editBarPressed = barButtonAt(x, y)
                    invalidate()
                    return true
                }
                editBarPressed = -1
                val sel = selectedGeometry()
                if (sel != null) {
                    val hp = handlePos(sel[0], sel[1], sel[2])
                    if (hypot(x - hp[0], y - hp[1]) <= dp(16f)) {
                        editDragKind = EDIT_RESIZE
                        editResizeStartDist = hypot(x - sel[0], y - sel[1]).coerceAtLeast(dp(4f))
                        editResizeBaseScale = if (editSelId == STICK_ID) {
                            (draft?.stickScale ?: 1f).coerceIn(0.6f, 1.6f)
                        } else {
                            (selectedControl()?.spec?.scale ?: 1f).coerceIn(0.5f, 2.0f)
                        }
                        return true
                    }
                }
                val c = hitControl(x, y, includeHidden = true)
                if (c != null) {
                    editSelId = c.spec.id
                    editDragKind = EDIT_DRAG
                    editGrabDx = c.cx - x
                    editGrabDy = c.cy - y
                    invalidate()
                    return true
                }
                if (hypot(x - stickCx, y - stickCy) <= stickR * 1.18f) {
                    editSelId = STICK_ID
                    editDragKind = EDIT_DRAG
                    editGrabDx = stickCx - x
                    editGrabDy = stickCy - y
                    invalidate()
                    return true
                }
                editSelId = null
                editDragKind = EDIT_NONE
                invalidate()
                return true
            }
            MotionEvent.ACTION_MOVE -> {
                if (editPointerId < 0) return true
                val idx = e.findPointerIndex(editPointerId)
                if (idx < 0) return true
                val x = e.getX(idx)
                val y = e.getY(idx)
                when (editDragKind) {
                    EDIT_BAR -> {
                        val pressed = if (editBarRect.contains(x, y)) barButtonAt(x, y) else -1
                        if (pressed != editBarPressed) {
                            editBarPressed = pressed
                            invalidate()
                        }
                    }
                    EDIT_DRAG -> {
                        if (!editMoved && hypot(x - editDownX, y - editDownY) >= dp(8f)) {
                            editMoved = true
                        }
                        if (editMoved) moveSelectedTo(x + editGrabDx, y + editGrabDy)
                    }
                    EDIT_RESIZE -> resizeSelected(x, y)
                }
                return true
            }
            MotionEvent.ACTION_UP -> {
                if (editPointerId < 0 || e.getPointerId(e.actionIndex) != editPointerId) return true
                val x = e.getX(e.actionIndex)
                val y = e.getY(e.actionIndex)
                val kind = editDragKind
                val pressed = editBarPressed
                val moved = editMoved
                val sel = editSelId
                editDragKind = EDIT_NONE
                editBarPressed = -1
                editPointerId = -1
                when (kind) {
                    EDIT_BAR -> {
                        val which = if (editBarRect.contains(x, y)) barButtonAt(x, y) else -1
                        invalidate()
                        if (which >= 0 && which == pressed) {
                            when (which) {
                                0 -> exitEditMode(false)
                                1 -> showSettingsDialog()
                                2 -> exitEditMode(true)
                            }
                        }
                    }
                    EDIT_DRAG -> {
                        if (!moved && sel != null) {
                            if (sel == STICK_ID) {
                                showStickDialog()
                            } else {
                                selectedControl()?.let { showButtonDialog(it.spec) }
                            }
                        }
                        invalidate()
                    }
                    else -> invalidate()
                }
                return true
            }
            MotionEvent.ACTION_CANCEL -> {
                editDragKind = EDIT_NONE
                editBarPressed = -1
                editPointerId = -1
                invalidate()
                return true
            }
        }
        return true
    }

    private fun barButtonAt(x: Float, y: Float): Int = when {
        editCancelRect.contains(x, y) -> 0
        editSettingsRect.contains(x, y) -> 1
        editSaveRect.contains(x, y) -> 2
        else -> -1
    }

    // ------------------------------------------------------------ dialogos do editor

    private fun dd(v: Int): Int = (v * resources.displayMetrics.density).toInt()

    private fun dialogColumn(): LinearLayout = LinearLayout(context).apply {
        orientation = LinearLayout.VERTICAL
        setPadding(dd(20), dd(6), dd(20), dd(4))
    }

    private fun fieldLabel(text: String): TextView = TextView(context).apply {
        this.text = text
        textSize = 13f
        setTextColor(context.getColor(R.color.muted))
        setPadding(0, dd(8), 0, dd(2))
    }

    private fun fieldRow(label: String, field: View): LinearLayout = LinearLayout(context).apply {
        orientation = LinearLayout.HORIZONTAL
        gravity = Gravity.CENTER_VERTICAL
        setPadding(0, dd(6), 0, 0)
        addView(TextView(context).apply {
            text = label
            textSize = 13f
            setTextColor(context.getColor(R.color.muted))
            layoutParams = LinearLayout.LayoutParams(dd(118), LinearLayout.LayoutParams.WRAP_CONTENT)
        })
        field.layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        addView(field)
    }

    private fun textField(value: String, hintText: String = "", numeric: Boolean = false): EditText =
        EditText(context).apply {
            setText(value)
            hint = hintText
            inputType = if (numeric) InputType.TYPE_CLASS_NUMBER else InputType.TYPE_CLASS_TEXT
            background = context.getDrawable(R.drawable.bg_input)
            setTextColor(context.getColor(R.color.text))
            setHintTextColor(context.getColor(R.color.dim))
            textSize = 14f
            setPadding(dd(12), dd(7), dd(12), dd(7))
            maxLines = 1
        }

    private fun keySpinner(current: String): Spinner {
        val keys = ArrayList<String>(GamepadKeys.ALL)
        if (current.isNotEmpty() && current !in keys) keys.add(0, current)
        val labels = keys.map { GamepadKeys.display(it) }
        val sp = Spinner(context)
        val ad = ArrayAdapter(context, android.R.layout.simple_spinner_item, labels)
        ad.setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item)
        sp.adapter = ad
        sp.tag = keys
        val idx = keys.indexOf(current)
        if (idx >= 0) sp.setSelection(idx)
        return sp
    }

    private fun mouseSpinner(current: String): Spinner {
        val keys = GamepadKeys.MOUSE
        val labels = listOf("Esquerdo", "Direito", "Meio")
        val sp = Spinner(context)
        val ad = ArrayAdapter(context, android.R.layout.simple_spinner_item, labels)
        ad.setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item)
        sp.adapter = ad
        sp.tag = keys
        val idx = keys.indexOf(current)
        if (idx >= 0) sp.setSelection(idx)
        return sp
    }

    @Suppress("UNCHECKED_CAST")
    private fun selectedKey(sp: Spinner): String {
        val keys = sp.tag as? List<String> ?: return ""
        return keys.getOrNull(sp.selectedItemPosition).orEmpty()
    }

    private fun showDialog(builder: AlertDialog.Builder, content: View) {
        val scroll = ScrollView(context).apply {
            isFocusableInTouchMode = true
            addView(content)
            requestFocus()
        }
        builder.setView(scroll).show()
    }

    private fun showButtonDialog(spec: GamepadButton) {
        val d = draft ?: return
        val cur = d.buttons.firstOrNull { it.id == spec.id } ?: spec
        val accent = ColorStateList.valueOf(context.getColor(R.color.accent))
        val col = dialogColumn()

        val nameField = textField(cur.label)
        col.addView(fieldRow("Nome", nameField))
        col.addView(fieldLabel("Ação"))
        val group = RadioGroup(context).apply { orientation = RadioGroup.HORIZONTAL }
        fun radio(text: String): RadioButton = RadioButton(context).apply {
            id = View.generateViewId()
            this.text = text
            textSize = 13f
            setTextColor(context.getColor(R.color.text))
            buttonTintList = accent
        }
        val rbKey = radio("Tecla")
        val rbMouse = radio("Mouse")
        val rbTap = radio("Toque/segurar")
        group.addView(rbKey)
        group.addView(rbMouse)
        group.addView(rbTap)
        col.addView(group)

        val keySp = keySpinner(cur.key.ifEmpty { "space" })
        val keySection = LinearLayout(context).apply { orientation = LinearLayout.VERTICAL }
        keySection.addView(fieldRow("Tecla", keySp))

        val mouseSp = mouseSpinner(cur.mouse.ifEmpty { "left" })
        val mouseSection = LinearLayout(context).apply { orientation = LinearLayout.VERTICAL }
        mouseSection.addView(fieldRow("Botão", mouseSp))

        val tapKeySp = keySpinner(cur.key.ifEmpty { "g" })
        val holdKeySp = keySpinner(cur.holdKey.ifEmpty { "f" })
        val holdMsField = textField(cur.holdMs.toString(), numeric = true)
        val tapSection = LinearLayout(context).apply { orientation = LinearLayout.VERTICAL }
        tapSection.addView(fieldRow("Toque curto", tapKeySp))
        tapSection.addView(fieldRow("Segurar", holdKeySp))
        tapSection.addView(fieldRow("Tempo (ms)", holdMsField))

        col.addView(keySection)
        col.addView(mouseSection)
        col.addView(tapSection)

        val hiddenCheck = CheckBox(context).apply {
            text = "Ocultar no jogo"
            textSize = 13f
            isChecked = cur.hidden
            setTextColor(context.getColor(R.color.text))
            buttonTintList = accent
            setPadding(0, dd(8), 0, 0)
        }
        col.addView(hiddenCheck)
        col.addView(TextView(context).apply {
            text = "Arraste o botão para mover. Toque sem arrastar para abrir esta janela. " +
                "Use a alça + para redimensionar."
            textSize = 11.5f
            setTextColor(context.getColor(R.color.dim))
            setPadding(0, dd(8), 0, 0)
        })

        fun syncSections() {
            val checked = group.checkedRadioButtonId
            keySection.visibility = if (checked == rbKey.id) View.VISIBLE else View.GONE
            mouseSection.visibility = if (checked == rbMouse.id) View.VISIBLE else View.GONE
            tapSection.visibility = if (checked == rbTap.id) View.VISIBLE else View.GONE
        }
        when (cur.type) {
            "key" -> group.check(rbKey.id)
            "mouse" -> group.check(rbMouse.id)
            else -> group.check(rbTap.id)
        }
        syncSections()
        group.setOnCheckedChangeListener { _, _ -> syncSections() }

        val builder = AlertDialog.Builder(context)
            .setTitle("Editar: ${cur.label}")
            .setPositiveButton("Salvar") { _, _ ->
                val newLabel = nameField.text.toString().trim().take(24).ifEmpty { cur.label }
                val type = when (group.checkedRadioButtonId) {
                    rbKey.id -> "key"
                    rbMouse.id -> "mouse"
                    else -> "taphold"
                }
                val updated = when (type) {
                    "key" -> cur.copy(
                        label = newLabel,
                        type = "key",
                        key = selectedKey(keySp),
                        mouse = "",
                        holdKey = "",
                        hidden = hiddenCheck.isChecked
                    )
                    "mouse" -> cur.copy(
                        label = newLabel,
                        type = "mouse",
                        mouse = GamepadKeys.MOUSE.getOrElse(mouseSp.selectedItemPosition) { "left" },
                        key = "",
                        holdKey = "",
                        hidden = hiddenCheck.isChecked
                    )
                    else -> cur.copy(
                        label = newLabel,
                        type = "taphold",
                        key = selectedKey(tapKeySp),
                        holdKey = selectedKey(holdKeySp),
                        holdMs = holdMsField.text.toString().trim().toLongOrNull()
                            ?.coerceIn(150L, 2000L) ?: cur.holdMs,
                        mouse = "",
                        hidden = hiddenCheck.isChecked
                    )
                }
                val ddraft = draft ?: return@setPositiveButton
                applyDraft(
                    ddraft.copy(
                        buttons = ddraft.buttons.map { if (it.id == cur.id) updated else it }
                    )
                )
            }
            .setNeutralButton("Redefinir") { _, _ ->
                val ddraft = draft ?: return@setNeutralButton
                applyDraft(
                    ddraft.copy(
                        buttons = ddraft.buttons.map {
                            if (it.id == cur.id) it.copy(x = null, y = null, scale = 1f) else it
                        }
                    )
                )
            }
            .setNegativeButton("Cancelar", null)
        showDialog(builder, col)
    }

    private fun showStickDialog() {
        val d = draft ?: return
        val upSp = keySpinner(d.stickUp)
        val downSp = keySpinner(d.stickDown)
        val leftSp = keySpinner(d.stickLeft)
        val rightSp = keySpinner(d.stickRight)
        val col = dialogColumn()
        col.addView(fieldRow("Cima", upSp))
        col.addView(fieldRow("Baixo", downSp))
        col.addView(fieldRow("Esquerda", leftSp))
        col.addView(fieldRow("Direita", rightSp))
        col.addView(TextView(context).apply {
            text = "Cada direção segura a tecla escolhida enquanto o dedo estiver no analógico. " +
                "Arraste para mover e use a alça + para redimensionar."
            textSize = 11.5f
            setTextColor(context.getColor(R.color.dim))
            setPadding(0, dd(10), 0, 0)
        })
        val builder = AlertDialog.Builder(context)
            .setTitle("Editar: Analógico")
            .setPositiveButton("Salvar") { _, _ ->
                val ddraft = draft ?: return@setPositiveButton
                applyDraft(
                    ddraft.copy(
                        stickUp = selectedKey(upSp).ifEmpty { ddraft.stickUp },
                        stickDown = selectedKey(downSp).ifEmpty { ddraft.stickDown },
                        stickLeft = selectedKey(leftSp).ifEmpty { ddraft.stickLeft },
                        stickRight = selectedKey(rightSp).ifEmpty { ddraft.stickRight }
                    )
                )
            }
            .setNeutralButton("Redefinir") { _, _ ->
                val ddraft = draft ?: return@setNeutralButton
                applyDraft(ddraft.copy(stickX = null, stickY = null, stickScale = 1f))
            }
            .setNegativeButton("Cancelar", null)
        showDialog(builder, col)
    }

    private fun showSettingsDialog() {
        val d = draft ?: return
        val accent = ColorStateList.valueOf(context.getColor(R.color.accent))
        val col = dialogColumn()

        val transTitle = TextView(context).apply {
            textSize = 13f
            setTextColor(context.getColor(R.color.text))
            setPadding(0, dd(8), 0, 0)
        }
        val transSeek = SeekBar(context).apply {
            max = 65
            progress = ((1f - d.opacity.coerceIn(0.35f, 1f)) * 100f).roundToInt().coerceIn(0, 65)
            progressTintList = accent
            thumbTintList = accent
        }
        fun updateTrans() {
            transTitle.text = "Transparência do gamepad: ${transSeek.progress}%"
        }
        transSeek.setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
            override fun onProgressChanged(seekBar: SeekBar?, progress: Int, fromUser: Boolean) {
                updateTrans()
            }

            override fun onStartTrackingTouch(seekBar: SeekBar?) {}

            override fun onStopTrackingTouch(seekBar: SeekBar?) {}
        })
        updateTrans()
        col.addView(transTitle)
        col.addView(transSeek)

        val aimTitle = TextView(context).apply {
            textSize = 13f
            setTextColor(context.getColor(R.color.text))
            setPadding(0, dd(12), 0, 0)
        }
        val aimSeek = SeekBar(context).apply {
            max = 35
            progress = ((d.aimDistance.coerceIn(0.10f, 0.45f) * 100f).roundToInt() - 10)
                .coerceIn(0, 35)
            progressTintList = accent
            thumbTintList = accent
        }
        fun updateAim() {
            aimTitle.text = "Distância da mira: ${aimSeek.progress + 10}% da altura da janela"
        }
        aimSeek.setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
            override fun onProgressChanged(seekBar: SeekBar?, progress: Int, fromUser: Boolean) {
                updateAim()
            }

            override fun onStartTrackingTouch(seekBar: SeekBar?) {}

            override fun onStopTrackingTouch(seekBar: SeekBar?) {}
        })
        updateAim()
        col.addView(aimTitle)
        col.addView(aimSeek)

        col.addView(TextView(context).apply {
            text = "Salvo só neste aparelho, no perfil \"${d.name}\".\n" +
                "\"Restaurar padrão\" repõe posições, tamanhos, visibilidade, transparência e mira " +
                "(mantém as teclas)."
            textSize = 11.5f
            setTextColor(context.getColor(R.color.dim))
            setPadding(0, dd(12), 0, 0)
        })

        val builder = AlertDialog.Builder(context)
            .setTitle("Ajustes do gamepad")
            .setPositiveButton("OK") { _, _ ->
                val ddraft = draft ?: return@setPositiveButton
                val opacity = (1f - transSeek.progress / 100f).coerceIn(0.35f, 1f)
                val aim = ((aimSeek.progress + 10) / 100f).coerceIn(0.10f, 0.45f)
                applyDraft(ddraft.copy(opacity = opacity, aimDistance = aim))
            }
            .setNeutralButton("Restaurar padrão") { _, _ ->
                val ddraft = draft ?: return@setNeutralButton
                applyDraft(
                    ddraft.copy(
                        buttons = ddraft.buttons.map {
                            it.copy(x = null, y = null, scale = 1f, hidden = false)
                        },
                        stickX = null,
                        stickY = null,
                        stickScale = 1f,
                        opacity = 1f,
                        aimDistance = 0.30f
                    )
                )
            }
            .setNegativeButton("Cancelar", null)
        showDialog(builder, col)
    }

    // ------------------------------------------------------------ analogico

    private fun resetStick() {
        stickPointerId = -1
        stickDir = -1
        applyStickKeys(-1)
        knobX = 0f
        knobY = 0f
        invalidate()
    }

    private fun updateStick(x: Float, y: Float) {
        val dx = x - stickCx
        val dy = y - stickCy
        val dist = hypot(dx, dy)
        val clamped = min(dist, knobMax)
        if (dist > 0.001f) {
            knobX = dx / dist * clamped
            knobY = dy / dist * clamped
        } else {
            knobX = 0f
            knobY = 0f
        }
        val mag = dist / stickR
        var dir = stickDir
        if (dir < 0) {
            if (mag >= STICK_ENGAGE) dir = directionOf(dx, dy)
        } else if (mag <= STICK_RELEASE) {
            dir = -1
        } else {
            val next = directionOf(dx, dy)
            if (next != dir && angularDiffDeg(dx, dy, dir) >= DIR_SWITCH_DEG) dir = next
        }
        if (dir != stickDir) {
            stickDir = dir
            applyStickKeys(dir)
        }
        invalidate()
    }

    private fun directionOf(dx: Float, dy: Float): Int {
        // 0=L, 1=SE, 2=S, 3=SO, 4=O, 5=NO, 6=N, 7=NE (tela: y para baixo).
        val deg = Math.toDegrees(atan2(dy.toDouble(), dx.toDouble()))
        val idx = kotlin.math.floor((deg + 22.5) / 45.0).toInt()
        return ((idx % 8) + 8) % 8
    }

    private fun angularDiffDeg(dx: Float, dy: Float, dir: Int): Double {
        val ang = Math.toDegrees(atan2(dy.toDouble(), dx.toDouble()))
        var diff = abs(ang - dir * 45.0) % 360.0
        if (diff > 180.0) diff = 360.0 - diff
        return diff
    }

    private fun keysForDir(dir: Int): Set<String> {
        val out = LinkedHashSet<String>(2)
        if (dir < 0) return out
        val p = profile
        if (dir == 0 || dir == 1 || dir == 7) out.add(p.stickRight)
        if (dir == 1 || dir == 2 || dir == 3) out.add(p.stickDown)
        if (dir == 3 || dir == 4 || dir == 5) out.add(p.stickLeft)
        if (dir == 5 || dir == 6 || dir == 7) out.add(p.stickUp)
        return out
    }

    private fun applyStickKeys(dir: Int) {
        val want = keysForDir(dir)
        // Solta o que saiu antes de pressionar o que entrou (sem tecla presa).
        for (k in stickKeys.toList()) {
            if (k !in want) {
                stickKeys.remove(k)
                keyUp(k)
            }
        }
        for (k in want) {
            if (k.isNotEmpty() && k !in stickKeys) {
                stickKeys.add(k)
                keyDown(k)
            }
        }
    }

    // ------------------------------------------------------------ desenho

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        if (width <= 0 || height <= 0) return
        if (unit <= 0f) computeGeometry(width, height)
        if (collapsed && !editing) {
            drawCollapsed(canvas)
            return
        }
        // Transparencia global (Fase 3): no editor fica opaco para editar direito.
        val op = if (editing) 1f else profile.opacity.coerceIn(0.35f, 1f)
        val layer = if (op < 0.999f) {
            canvas.saveLayerAlpha(0f, 0f, width.toFloat(), height.toFloat(), (op * 255f).roundToInt())
        } else {
            -1
        }
        drawStick(canvas)
        for (c in controls) {
            if (c.spec.hidden && !editing) continue
            drawControl(canvas, c)
        }
        if (editing && editSelId == STICK_ID) {
            drawSelection(canvas, stickCx, stickCy, stickR)
        }
        if (!editing) {
            drawHideButton(canvas)
            drawEditButton(canvas)
            drawAim(canvas)
        }
        if (layer >= 0) canvas.restoreToCount(layer)
        if (editing) drawEditor(canvas)
    }

    /** Anel discreto da mira: origem do arrasto, linha e knob na direcao. */
    private fun drawAim(canvas: Canvas) {
        if (!aimActive) return
        strokePaint.pathEffect = null
        strokePaint.strokeWidth = dp(1.4f)
        strokePaint.color = COL_ACCENT_FAINT
        canvas.drawCircle(aimOx, aimOy, dp(AIM_RING_DP), strokePaint)
        strokePaint.strokeWidth = dp(2.2f)
        strokePaint.color = COL_ACCENT_SOFT
        canvas.drawLine(aimOx, aimOy, aimKnobX, aimKnobY, strokePaint)
        val kr = dp(AIM_KNOB_R_DP)
        fillPaint.color = COL_PANEL_PRESSED
        canvas.drawCircle(aimKnobX, aimKnobY, kr, fillPaint)
        strokePaint.strokeWidth = dp(2f)
        strokePaint.color = COL_ACCENT_BRIGHT
        canvas.drawCircle(aimKnobX, aimKnobY, kr, strokePaint)
    }

    private fun dp(v: Float): Float = v * unit

    private fun drawStick(canvas: Canvas) {
        // Base translucida com anel azul e marcas discretas de 8 direcoes.
        fillPaint.color = COL_PANEL
        canvas.drawCircle(stickCx, stickCy, stickR, fillPaint)
        strokePaint.pathEffect = null
        strokePaint.strokeWidth = dp(1.8f)
        strokePaint.color = COL_ACCENT_DIM
        canvas.drawCircle(stickCx, stickCy, stickR, strokePaint)
        strokePaint.color = COL_ACCENT_FAINT
        canvas.drawCircle(stickCx, stickCy, stickR * 0.78f, strokePaint)

        strokePaint.strokeWidth = dp(1.6f)
        strokePaint.color = COL_ACCENT_FAINT
        val active = stickDir >= 0
        for (i in 0 until 8) {
            val a = Math.toRadians(i * 45.0)
            val cos = kotlin.math.cos(a).toFloat()
            val sin = kotlin.math.sin(a).toFloat()
            val from = stickR * 0.86f
            val to = stickR * 0.94f
            canvas.drawLine(
                stickCx + cos * from, stickCy + sin * from,
                stickCx + cos * to, stickCy + sin * to,
                strokePaint
            )
        }

        // Knob (fantasminha): segue o dedo dentro do limite, volta ao centro.
        val kx = stickCx + knobX
        val ky = stickCy + knobY
        fillPaint.color = if (active) COL_ACCENT else COL_KNOB_IDLE
        canvas.drawCircle(kx, ky, knobR, fillPaint)
        strokePaint.strokeWidth = dp(2f)
        strokePaint.color = COL_GHOST_BRIGHT
        canvas.drawCircle(kx, ky, knobR, strokePaint)
        drawGhost(
            canvas, kx, ky, knobR * 1.05f,
            if (active) COL_BG else COL_GHOST
        )
        if (active) {
            strokePaint.strokeWidth = dp(2.4f)
            strokePaint.color = COL_ACCENT
            canvas.drawCircle(stickCx, stickCy, stickR + dp(4f), strokePaint)
        }
    }

    private fun drawControl(canvas: Canvas, c: Control) {
        if (c.r <= 0f) return
        val pressed = c.pressed && !editing
        val hidden = c.spec.hidden
        fillPaint.color = when {
            hidden -> COL_HIDDEN_FILL
            pressed -> COL_PANEL_PRESSED
            else -> COL_PANEL
        }
        canvas.drawCircle(c.cx, c.cy, c.r, fillPaint)
        strokePaint.strokeWidth = dp(if (pressed) 2.6f else 1.8f)
        strokePaint.color = when {
            hidden -> COL_HIDDEN_LINE
            pressed -> COL_ACCENT_BRIGHT
            c.holdActive -> COL_ACCENT_BRIGHT
            c.spec.type == "mouse" -> COL_ACCENT
            else -> COL_ACCENT_SOFT
        }
        strokePaint.pathEffect = if (hidden) dashEffect else null
        canvas.drawCircle(c.cx, c.cy, c.r, strokePaint)
        strokePaint.pathEffect = null
        if (pressed) {
            strokePaint.strokeWidth = dp(1.2f)
            strokePaint.color = COL_ACCENT_FAINT
            canvas.drawCircle(c.cx, c.cy, c.r + dp(3.5f), strokePaint)
        }
        val labelColor = when {
            hidden -> COL_HIDDEN_LINE
            c.holdActive -> COL_ACCENT_BRIGHT
            pressed -> COL_GHOST_BRIGHT
            else -> COL_TEXT
        }
        drawButtonLabel(canvas, c.spec.label, c.cx, c.cy, c.r, labelColor)
        if (editing && editSelId == c.spec.id) {
            drawSelection(canvas, c.cx, c.cy, c.r)
        }
    }

    /** Selecao do editor: anel brilhante + alca "+" para redimensionar. */
    private fun drawSelection(canvas: Canvas, cx: Float, cy: Float, r: Float) {
        strokePaint.pathEffect = null
        strokePaint.strokeWidth = dp(2.4f)
        strokePaint.color = COL_ACCENT_BRIGHT
        canvas.drawCircle(cx, cy, r + dp(5f), strokePaint)
        val hp = handlePos(cx, cy, r)
        fillPaint.color = COL_HANDLE
        canvas.drawCircle(hp[0], hp[1], dp(10f), fillPaint)
        strokePaint.strokeWidth = dp(1.8f)
        strokePaint.color = COL_BG
        canvas.drawCircle(hp[0], hp[1], dp(10f), strokePaint)
        strokePaint.strokeWidth = dp(2.2f)
        strokePaint.color = COL_BG
        canvas.drawLine(hp[0] - dp(4f), hp[1], hp[0] + dp(4f), hp[1], strokePaint)
        canvas.drawLine(hp[0], hp[1] - dp(4f), hp[0], hp[1] + dp(4f), strokePaint)
    }

    private fun drawButtonLabel(
        canvas: Canvas,
        text: String,
        cx: Float,
        cy: Float,
        r: Float,
        color: Int
    ) {
        textPaint.color = color
        val slash = text.indexOf('/')
        if (slash > 0) {
            val line1 = text.substring(0, slash).trim()
            val line2 = text.substring(slash + 1).trim()
            drawFitted(canvas, line1, cx, cy - r * 0.17f, r * 1.52f, r * 0.33f)
            drawFitted(canvas, line2, cx, cy + r * 0.25f, r * 1.42f, r * 0.25f)
        } else {
            drawFitted(canvas, text, cx, cy, r * 1.55f, r * 0.34f)
        }
    }

    private fun drawFitted(
        canvas: Canvas,
        text: String,
        cx: Float,
        centerY: Float,
        maxWidth: Float,
        desiredSize: Float
    ) {
        textPaint.textSize = max(desiredSize, dp(7.4f))
        val w = textPaint.measureText(text)
        if (w > maxWidth && w > 0f) textPaint.textSize *= maxWidth / w
        textPaint.textSize = max(textPaint.textSize, dp(6.4f))
        val fm = textPaint.fontMetrics
        val baseline = centerY - (fm.ascent + fm.descent) / 2f
        canvas.drawText(text, cx, baseline, textPaint)
    }

    private fun drawHideButton(canvas: Canvas) {
        fillPaint.color = if (hidePressed) COL_PANEL_PRESSED else COL_PANEL_SOFT
        canvas.drawCircle(hideCx, hideCy, hideR, fillPaint)
        strokePaint.pathEffect = null
        strokePaint.strokeWidth = dp(if (hidePressed) 2.2f else 1.6f)
        strokePaint.color = if (hidePressed) COL_ACCENT_BRIGHT else COL_ACCENT_SOFT
        canvas.drawCircle(hideCx, hideCy, hideR, strokePaint)
        drawGhost(canvas, hideCx, hideCy, hideR * 1.18f, COL_GHOST)
    }

    /** Botao do editor (Fase 3): tres controles deslizantes, ao lado do de esconder. */
    private fun drawEditButton(canvas: Canvas) {
        fillPaint.color = if (editPressed) COL_PANEL_PRESSED else COL_PANEL_SOFT
        canvas.drawCircle(editCx, editCy, editR, fillPaint)
        strokePaint.pathEffect = null
        strokePaint.strokeWidth = dp(if (editPressed) 2.2f else 1.6f)
        strokePaint.color = if (editPressed) COL_ACCENT_BRIGHT else COL_ACCENT_SOFT
        canvas.drawCircle(editCx, editCy, editR, strokePaint)
        strokePaint.strokeWidth = dp(1.7f)
        strokePaint.color = COL_GHOST
        val half = editR * 0.46f
        val knobR = editR * 0.14f
        for (i in -1..1) {
            val y = editCy + i * editR * 0.30f
            canvas.drawLine(editCx - half, y, editCx + half, y, strokePaint)
            val kx = editCx + when (i) {
                -1 -> -half * 0.40f
                0 -> half * 0.45f
                else -> -half * 0.05f
            }
            fillPaint.color = COL_ACCENT_BRIGHT
            canvas.drawCircle(kx, y, knobR, fillPaint)
        }
    }

    private fun drawCollapsed(canvas: Canvas) {
        val h = collapsedRect.height()
        fillPaint.color = if (hidePressed) COL_PANEL_PRESSED else COL_PANEL
        canvas.drawRoundRect(collapsedRect, h * 0.5f, h * 0.5f, fillPaint)
        strokePaint.pathEffect = null
        strokePaint.strokeWidth = dp(1.8f)
        strokePaint.color = if (hidePressed) COL_ACCENT_BRIGHT else COL_ACCENT_SOFT
        canvas.drawRoundRect(collapsedRect, h * 0.5f, h * 0.5f, strokePaint)

        val gx = collapsedRect.left + h * 0.52f
        drawGhost(canvas, gx, collapsedRect.centerY(), h * 0.64f, COL_GHOST)

        textPaint.color = COL_GHOST
        textPaint.textSize = dp(11.5f)
        val tx = (gx + h * 0.36f + collapsedRect.right) / 2f
        val fm = textPaint.fontMetrics
        val baseline = collapsedRect.centerY() - (fm.ascent + fm.descent) / 2f
        canvas.drawText("Controle", tx, baseline, textPaint)
    }

    /** Barra do editor (Cancelar | Ajustes | Salvar) e dica de uso. */
    private fun drawEditor(canvas: Canvas) {
        val h = editBarRect.height()
        fillPaint.color = COL_EDITOR_BAR
        canvas.drawRoundRect(editBarRect, h * 0.5f, h * 0.5f, fillPaint)
        strokePaint.pathEffect = null
        strokePaint.strokeWidth = dp(1.6f)
        strokePaint.color = COL_ACCENT_SOFT
        canvas.drawRoundRect(editBarRect, h * 0.5f, h * 0.5f, strokePaint)

        strokePaint.strokeWidth = dp(1f)
        strokePaint.color = COL_ACCENT_FAINT
        val sepInset = h * 0.22f
        canvas.drawLine(
            editCancelRect.right, editBarRect.top + sepInset,
            editCancelRect.right, editBarRect.bottom - sepInset, strokePaint
        )
        canvas.drawLine(
            editSettingsRect.right, editBarRect.top + sepInset,
            editSettingsRect.right, editBarRect.bottom - sepInset, strokePaint
        )
        drawBarLabel(canvas, "Cancelar", editCancelRect, COL_TEXT)
        drawBarLabel(canvas, "Ajustes", editSettingsRect, COL_ACCENT)
        drawBarLabel(canvas, "Salvar", editSaveRect, COL_ACCENT_BRIGHT)

        val line1 = "Arraste para mover • toque para editar nome, tecla e visibilidade"
        val line2 = "Alça + redimensiona • perfil: ${profile.name}"
        val maxW = max(width - dp(28f), dp(40f))
        var size = dp(10.5f)
        textPaint.textSize = size
        var tw = max(textPaint.measureText(line1), textPaint.measureText(line2))
        if (tw > maxW && tw > 0f) {
            size *= maxW / tw
            textPaint.textSize = size
            tw = max(textPaint.measureText(line1), textPaint.measureText(line2))
        }
        textPaint.color = COL_GHOST
        val lineH = size * 1.32f
        val padX = dp(12f)
        val padY = dp(7f)
        val top = editBarRect.bottom + dp(6f)
        val hint = RectF(
            (width - tw) / 2f - padX,
            top,
            (width + tw) / 2f + padX,
            top + padY * 2f + lineH * 2f
        )
        fillPaint.color = COL_HINT_BG
        canvas.drawRoundRect(hint, dp(8f), dp(8f), fillPaint)
        strokePaint.strokeWidth = dp(1f)
        strokePaint.color = COL_ACCENT_FAINT
        canvas.drawRoundRect(hint, dp(8f), dp(8f), strokePaint)
        val fm = textPaint.fontMetrics
        val base1 = top + padY - fm.ascent
        canvas.drawText(line1, width / 2f, base1, textPaint)
        canvas.drawText(line2, width / 2f, base1 + lineH, textPaint)
    }

    private fun drawBarLabel(canvas: Canvas, text: String, rect: RectF, color: Int) {
        textPaint.color = color
        textPaint.textSize = dp(12.5f)
        val w = textPaint.measureText(text)
        val maxW = rect.width() - dp(10f)
        if (w > maxW && w > 0f) textPaint.textSize *= maxW / w
        val fm = textPaint.fontMetrics
        val baseline = rect.centerY() - (fm.ascent + fm.descent) / 2f
        canvas.drawText(text, rect.centerX(), baseline, textPaint)
    }

    /** Fantasminha do Poltergeist (cabeca arredondada + barra ondulada). */
    private fun drawGhost(canvas: Canvas, cx: Float, cy: Float, size: Float, color: Int) {
        val half = size * 0.42f
        val top = cy - size * 0.48f
        val bottom = cy + size * 0.46f
        val l = cx - half
        val r = cx + half
        ghostPath.reset()
        ghostPath.moveTo(l, bottom)
        ghostPath.lineTo(l, cy - size * 0.04f)
        ghostPath.cubicTo(l, top - size * 0.06f, r, top - size * 0.06f, r, cy - size * 0.04f)
        ghostPath.lineTo(r, bottom)
        val step = (r - l) / 3f
        ghostPath.quadTo(r - step * 0.5f, bottom - size * 0.16f, r - step, bottom)
        ghostPath.quadTo(r - step * 1.5f, bottom - size * 0.16f, r - step * 2f, bottom)
        ghostPath.quadTo(l + step * 0.5f, bottom - size * 0.16f, l, bottom)
        ghostPath.close()
        fillPaint.color = color
        canvas.drawPath(ghostPath, fillPaint)

        // Olhinhos vazados na cor do painel.
        fillPaint.color = COL_BG
        val eye = max(size * 0.085f, dp(1.2f))
        canvas.drawCircle(cx - size * 0.15f, cy - size * 0.08f, eye, fillPaint)
        canvas.drawCircle(cx + size * 0.15f, cy - size * 0.08f, eye, fillPaint)
    }

    companion object {
        private const val STICK_ID = "stick"

        private const val KIND_NONE = 0
        private const val KIND_STICK = 1
        private const val KIND_BUTTON = 2
        private const val KIND_HIDE = 3
        private const val KIND_EDIT = 4

        private const val EDIT_NONE = 0
        private const val EDIT_BAR = 1
        private const val EDIT_DRAG = 2
        private const val EDIT_RESIZE = 3

        private const val TAP_PULSE_MS = 55L
        private const val LONG_PRESS_MS = 600L

        // Mira (Fase 2): zona morta para nao tremer a mira e raio do knob.
        private const val AIM_DEAD_DP = 14f
        private const val AIM_KNOB_DP = 52f
        private const val AIM_RING_DP = 30f
        private const val AIM_KNOB_R_DP = 9f

        private const val STICK_ENGAGE = 0.34f
        private const val STICK_RELEASE = 0.22f
        private const val DIR_SWITCH_DEG = 30.5 // 22.5 + histerese de 8 graus

        private val COL_BG = Color.rgb(0x0B, 0x0C, 0x15)
        private val COL_PANEL = Color.argb(0xC4, 0x14, 0x17, 0x2A)
        private val COL_PANEL_SOFT = Color.argb(0xB0, 0x18, 0x1C, 0x31)
        private val COL_PANEL_PRESSED = Color.argb(0xE6, 0x1B, 0x27, 0x40)
        private val COL_KNOB_IDLE = Color.argb(0xD8, 0x1B, 0x27, 0x40)
        private val COL_ACCENT = Color.rgb(0x9D, 0xC0, 0xEE)
        private val COL_ACCENT_BRIGHT = Color.rgb(0xEA, 0xF2, 0xFF)
        private val COL_ACCENT_SOFT = Color.argb(0xCC, 0x9D, 0xC0, 0xEE)
        private val COL_ACCENT_DIM = Color.argb(0x99, 0x9D, 0xC0, 0xEE)
        private val COL_ACCENT_FAINT = Color.argb(0x44, 0x9D, 0xC0, 0xEE)
        private val COL_GHOST = Color.rgb(0xC9, 0xD7, 0xEC)
        private val COL_GHOST_BRIGHT = Color.rgb(0xEA, 0xF2, 0xFF)
        private val COL_TEXT = Color.rgb(0xE9, 0xEE, 0xF8)
        private val COL_HIDDEN_FILL = Color.argb(0x44, 0x14, 0x17, 0x2A)
        private val COL_HIDDEN_LINE = Color.argb(0xAA, 0x9D, 0xC0, 0xEE)
        private val COL_EDITOR_BAR = Color.argb(0xF0, 0x14, 0x17, 0x2A)
        private val COL_HINT_BG = Color.argb(0xCC, 0x0B, 0x0C, 0x15)
        private val COL_HANDLE = Color.rgb(0x9D, 0xC0, 0xEE)
    }
}
