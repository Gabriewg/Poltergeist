// SPDX-License-Identifier: AGPL-3.0-or-later
package io.github.gabriewg.poltergeist

import android.content.Context
import android.graphics.Canvas
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.RadialGradient
import android.graphics.Rect
import android.graphics.Shader
import android.graphics.Typeface
import android.graphics.drawable.Drawable
import android.util.AttributeSet
import android.view.View
import kotlin.random.Random

/**
 * Fundo estatico do modo so' touchpad (Fase 1): noite azul, estrelinhas em
 * pixel e o fantasminha do app. Nao tem animacao nem ticker: desenha uma vez
 * por invalidacao e fica parado, gastando o minimo de bateria.
 */
class TouchpadBackgroundView @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
    defStyleAttr: Int = 0
) : View(context, attrs, defStyleAttr) {

    private class Star(
        val x: Float,
        val y: Float,
        val size: Float,
        val alpha: Int,
        val color: Int,
        val cross: Boolean
    )

    private val density = resources.displayMetrics.density
    private val scaled = resources.displayMetrics.scaledDensity
    private val random = Random(0x504F4C) // "POL", mesmo seed do StarfieldView
    private val stars = ArrayList<Star>(92)

    private val bgPaint = Paint()
    private val glowPaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val starPaint = Paint() // sem antialias: estrela em pixel
    private val titlePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = 0xFFEAF2FF.toInt()
        textAlign = Paint.Align.CENTER
        textSize = 22f * scaled
        typeface = carregarFonte()
    }
    private val hintPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = 0xFF9AA8C0.toInt()
        textAlign = Paint.Align.CENTER
        textSize = 11.5f * scaled
        typeface = carregarFonte()
    }

    private val ghost: Drawable? = context.getDrawable(R.drawable.fantasma)?.mutate()
    private val ghostBounds = Rect()
    private val title = context.getString(R.string.touchpad_bg_title)
    private val hint = context.getString(R.string.touchpad_bg_hint)

    private val cores = intArrayOf(
        0xFFEAF2FF.toInt(),
        0xFFC9D7EC.toInt(),
        0xFF9DC0EE.toInt(),
        0xFFB5D1F6.toInt()
    )

    private fun carregarFonte(): Typeface = try {
        resources.getFont(R.font.pixelify_sans)
    } catch (_: Exception) {
        Typeface.create(Typeface.SANS_SERIF, Typeface.BOLD)
    }

    override fun onSizeChanged(w: Int, h: Int, oldw: Int, oldh: Int) {
        super.onSizeChanged(w, h, oldw, oldh)
        if (w <= 0 || h <= 0) return
        bgPaint.shader = LinearGradient(
            0f, 0f, 0f, h.toFloat(),
            intArrayOf(0xFF0B1230.toInt(), 0xFF0D173B.toInt(), 0xFF080910.toInt()),
            floatArrayOf(0f, 0.55f, 1f),
            Shader.TileMode.CLAMP
        )
        val gs = minOf(w * 0.30f, h * 0.42f)
        val cx = w / 2f
        val cy = h * 0.40f
        ghostBounds.set(
            (cx - gs / 2f).toInt(),
            (cy - gs / 2f).toInt(),
            (cx + gs / 2f).toInt(),
            (cy + gs / 2f).toInt()
        )
        ghost?.setBounds(ghostBounds)
        ghost?.alpha = 235
        glowPaint.shader = RadialGradient(
            cx, cy, gs * 0.95f,
            intArrayOf(0x336082BE, 0x1A7852C8, 0x000B0C15),
            floatArrayOf(0f, 0.55f, 1f),
            Shader.TileMode.CLAMP
        )
        seedStars(w, h)
        invalidate()
    }

    private fun seedStars(w: Int, h: Int) {
        stars.clear()
        repeat(92) {
            val cross = random.nextFloat() < 0.08f
            stars.add(
                Star(
                    x = random.nextFloat() * w,
                    y = random.nextFloat() * h,
                    size = (1.4f + random.nextFloat() * 2.0f) * density,
                    alpha = 70 + random.nextInt(150),
                    color = cores[random.nextInt(cores.size)],
                    cross = cross
                )
            )
        }
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        val w = width.toFloat()
        val h = height.toFloat()
        canvas.drawRect(0f, 0f, w, h, bgPaint)
        canvas.drawRect(0f, 0f, w, h, glowPaint)

        for (star in stars) {
            starPaint.color = star.color
            starPaint.alpha = star.alpha
            val s = star.size
            if (star.cross) {
                val braco = s * 2.2f
                canvas.drawRect(star.x - braco, star.y - s / 2f, star.x + braco, star.y + s / 2f, starPaint)
                canvas.drawRect(star.x - s / 2f, star.y - braco, star.x + s / 2f, star.y + braco, starPaint)
            } else {
                canvas.drawRect(star.x, star.y, star.x + s, star.y + s, starPaint)
            }
        }

        ghost?.draw(canvas)

        val cx = w / 2f
        val tituloY = ghostBounds.bottom + 34f * scaled
        canvas.drawText(title, cx, tituloY, titlePaint)
        canvas.drawText(hint, cx, tituloY + 24f * scaled, hintPaint)
    }
}
