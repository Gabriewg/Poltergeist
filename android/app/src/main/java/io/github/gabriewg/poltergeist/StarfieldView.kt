// SPDX-License-Identifier: AGPL-3.0-or-later
package io.github.gabriewg.poltergeist

import android.content.Context
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.RadialGradient
import android.graphics.Shader
import android.util.AttributeSet
import android.view.View
import kotlin.math.sin
import kotlin.random.Random

/**
 * Fundo da tela de conexao: estrelinhas azuis a deriva e um brilho suave no
 * topo, como no hero do site. E' so' enfeite: fica GONE durante o video.
 */
class StarfieldView @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
    defStyleAttr: Int = 0
) : View(context, attrs, defStyleAttr) {

    private class Star(
        var x: Float,
        var y: Float,
        val radius: Float,
        val speed: Float,
        val baseAlpha: Int,
        val phase: Float
    )

    private val density = resources.displayMetrics.density
    private val random = Random(0x504F4C) // "POL"
    private val stars = ArrayList<Star>(44)
    private val starPaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val glowPaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private var lastFrameNs = 0L
    private var seconds = 0f

    private val ticker = object : Runnable {
        override fun run() {
            if (visibility != VISIBLE || !isAttachedToWindow) return
            val now = System.nanoTime()
            if (lastFrameNs == 0L) lastFrameNs = now
            val dt = ((now - lastFrameNs) / 1_000_000_000f).coerceIn(0f, 0.05f)
            lastFrameNs = now
            step(dt)
            invalidate()
            postOnAnimation(this)
        }
    }

    init {
        starPaint.color = 0xFFC9D7EC.toInt()
    }

    override fun onSizeChanged(w: Int, h: Int, oldw: Int, oldh: Int) {
        super.onSizeChanged(w, h, oldw, oldh)
        glowPaint.shader = if (w > 0 && h > 0) {
            RadialGradient(
                w / 2f, 0f, h * 0.62f,
                intArrayOf(0x2E6082BE, 0x147852C8, 0x000B0C15),
                floatArrayOf(0f, 0.55f, 1f),
                Shader.TileMode.CLAMP
            )
        } else {
            null
        }
        seed(w, h)
    }

    private fun seed(w: Int, h: Int) {
        stars.clear()
        if (w <= 0 || h <= 0) return
        repeat(44) {
            stars.add(
                Star(
                    x = random.nextFloat() * w,
                    y = random.nextFloat() * h,
                    radius = (0.55f + random.nextFloat() * 1.15f) * density,
                    speed = (2f + random.nextFloat() * 6f) * density,
                    baseAlpha = 70 + random.nextInt(150),
                    phase = random.nextFloat() * 6.283f
                )
            )
        }
    }

    private fun step(dt: Float) {
        if (dt <= 0f || stars.isEmpty()) return
        seconds += dt
        val w = width.toFloat()
        val h = height.toFloat()
        for (star in stars) {
            star.y -= star.speed * dt
            if (star.y < -4f * density) {
                star.y = h + 4f * density
                star.x = random.nextFloat() * w
            }
        }
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        canvas.drawRect(0f, 0f, width.toFloat(), height.toFloat(), glowPaint)
        for (star in stars) {
            val twinkle = 0.55f + 0.45f * sin(seconds * 0.7f + star.phase)
            starPaint.alpha = (star.baseAlpha * twinkle).toInt().coerceIn(0, 255)
            canvas.drawCircle(star.x, star.y, star.radius, starPaint)
        }
    }

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        if (visibility == VISIBLE) {
            lastFrameNs = 0L
            removeCallbacks(ticker)
            postOnAnimation(ticker)
        }
    }

    override fun onDetachedFromWindow() {
        removeCallbacks(ticker)
        super.onDetachedFromWindow()
    }

    override fun onVisibilityChanged(changedView: View, visibility: Int) {
        super.onVisibilityChanged(changedView, visibility)
        if (visibility == VISIBLE && isAttachedToWindow) {
            lastFrameNs = 0L
            removeCallbacks(ticker)
            postOnAnimation(ticker)
        } else {
            removeCallbacks(ticker)
        }
    }
}
