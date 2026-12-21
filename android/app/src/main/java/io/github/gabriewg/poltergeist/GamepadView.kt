// SPDX-License-Identifier: AGPL-3.0-or-later
package io.github.gabriewg.poltergeist

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RectF
import android.graphics.Typeface
import android.util.AttributeSet
import android.view.MotionEvent
import android.view.View
import kotlin.math.abs
import kotlin.math.atan2
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min

/**
 * Gamepad de toque desenhado por cima do video remoto (Fase 1).
 *
 * - Nao usa biblioteca nova: Canvas + MotionEvent nativo.
 * - So' consome os toques dentro dos controles; o resto continua indo para o
 *   RemoteView (mouse/toque remoto).
 * - Cada dedo e' independente (multitouch): andar, atacar e dar dash juntos.
 * - Soltar o dedo, sair do botao, esconder o controle, minimizar o app ou cair
 *   a conexao solta tudo o que estava pressionado (sem tecla presa no PC).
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

    var profile: GamepadProfile = GamepadStore.hades()
        set(value) {
            releaseAllInputs()
            field = value
            rebuildControls()
            if (width > 0 && height > 0) computeGeometry(width, height)
            invalidate()
        }

    private class Control(val spec: GamepadButton) {
        var cx = 0f
        var cy = 0f
        var r = 0f
        var hit = 0f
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
    private var knobR = 0f
    private var knobMax = 0f
    private var hideCx = 0f
    private var hideCy = 0f
    private var hideR = 0f
    private var hidePressed = false
    private var unit = 1f
    private val collapsedRect = RectF()

    // Mira (Fase 2): anel discreto no ponto onde o dedo comecou o arrasto.
    private var aimPointerId = -1
    private var aimActive = false
    private var aimOx = 0f
    private var aimOy = 0f
    private var aimKnobX = 0f
    private var aimKnobY = 0f

    private var collapsed = false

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
        // A mira nao tem tecla para soltar: o cursor fica onde estava; so' o
        // arrasto e o anel somem.
        aimPointerId = -1
        aimActive = false
        invalidate()
    }

    /** Nova sessao: controles visiveis de novo e nada pressionado. */
    fun resetUi() {
        releaseAllInputs()
        collapsed = false
        invalidate()
    }

    override fun onDetachedFromWindow() {
        releaseAllInputs()
        super.onDetachedFromWindow()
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

        stickCx = u(102f)
        stickCy = barTop - u(82f)
        stickR = u(82f)
        knobR = u(34f)
        knobMax = u(54f)

        hideCx = u(36f)
        hideCy = u(36f)
        hideR = u(20f)
        collapsedRect.set(u(10f), u(14f), u(124f), u(52f))

        for (c in controls) {
            when (c.spec.id) {
                "attack" -> place(c, w - u(86f), barTop - u(46f), u(46f))
                "dash" -> place(c, w - u(190f), barTop - u(50f), u(31f))
                "special" -> place(c, w - u(182f), barTop - u(124f), u(36f))
                "cast" -> place(c, w - u(272f), barTop - u(74f), u(31f))
                "interact" -> place(c, w - u(272f), barTop - u(154f), u(25f))
                "invoke" -> place(c, w - u(356f), barTop - u(98f), u(25f))
                "call" -> place(c, w - u(92f), barTop - u(156f), u(29f))
                "pause" -> place(c, w - u(42f), belowTopBar, u(24f))
                else -> place(c, w - u(130f), barTop - u(230f), u(26f))
            }
            c.hit = c.r + u(6f)
        }
        // Se o layout mudou depois de um toque, nenhum dedo fica preso.
        if (pointers.isNotEmpty()) releaseAllInputs()
    }

    private fun place(c: Control, cx: Float, cy: Float, r: Float) {
        c.cx = cx
        c.cy = cy
        c.r = r
    }

    private fun hitControl(x: Float, y: Float): Control? {
        for (c in controls) {
            if (c.r > 0f && hypot(x - c.cx, y - c.cy) <= c.hit) return c
        }
        return null
    }

    private fun hitHide(x: Float, y: Float): Boolean =
        hypot(x - hideCx, y - hideCy) <= hideR + unit * 8f

    private fun hitCollapsed(x: Float, y: Float): Boolean {
        val m = unit * 8f
        return x >= collapsedRect.left - m && x <= collapsedRect.right + m &&
            y >= collapsedRect.top - m && y <= collapsedRect.bottom + m
    }

    // ------------------------------------------------------------ toque

    override fun onTouchEvent(e: MotionEvent): Boolean {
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
                        collapsed = false
                    } else {
                        // Esconde o controle: nada pode ficar pressionado no PC.
                        releaseAllInputs()
                        collapsed = true
                    }
                    invalidate()
                    performClick()
                }
            }
        }
    }

    override fun performClick(): Boolean = super.performClick()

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
        if (collapsed) {
            drawCollapsed(canvas)
            return
        }
        drawStick(canvas)
        for (c in controls) drawControl(canvas, c)
        drawHideButton(canvas)
        drawAim(canvas)
    }

    /** Anel discreto da mira: origem do arrasto, linha e knob na direcao. */
    private fun drawAim(canvas: Canvas) {
        if (!aimActive) return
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
        val pressed = c.pressed
        fillPaint.color = if (pressed) COL_PANEL_PRESSED else COL_PANEL
        canvas.drawCircle(c.cx, c.cy, c.r, fillPaint)
        strokePaint.strokeWidth = dp(if (pressed) 2.6f else 1.8f)
        strokePaint.color = when {
            pressed -> COL_ACCENT_BRIGHT
            c.holdActive -> COL_ACCENT_BRIGHT
            c.spec.type == "mouse" -> COL_ACCENT
            else -> COL_ACCENT_SOFT
        }
        canvas.drawCircle(c.cx, c.cy, c.r, strokePaint)
        if (pressed) {
            strokePaint.strokeWidth = dp(1.2f)
            strokePaint.color = COL_ACCENT_FAINT
            canvas.drawCircle(c.cx, c.cy, c.r + dp(3.5f), strokePaint)
        }
        val labelColor = when {
            c.holdActive -> COL_ACCENT_BRIGHT
            pressed -> COL_GHOST_BRIGHT
            else -> COL_TEXT
        }
        drawButtonLabel(canvas, c.spec.label, c.cx, c.cy, c.r, labelColor)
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
        strokePaint.strokeWidth = dp(if (hidePressed) 2.2f else 1.6f)
        strokePaint.color = if (hidePressed) COL_ACCENT_BRIGHT else COL_ACCENT_SOFT
        canvas.drawCircle(hideCx, hideCy, hideR, strokePaint)
        drawGhost(canvas, hideCx, hideCy, hideR * 1.18f, COL_GHOST)
    }

    private fun drawCollapsed(canvas: Canvas) {
        val h = collapsedRect.height()
        fillPaint.color = if (hidePressed) COL_PANEL_PRESSED else COL_PANEL
        canvas.drawRoundRect(collapsedRect, h * 0.5f, h * 0.5f, fillPaint)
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
        private const val KIND_NONE = 0
        private const val KIND_STICK = 1
        private const val KIND_BUTTON = 2
        private const val KIND_HIDE = 3

        private const val TAP_PULSE_MS = 55L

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
    }
}
