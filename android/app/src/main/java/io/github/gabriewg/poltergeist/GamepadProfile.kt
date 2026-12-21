// SPDX-License-Identifier: AGPL-3.0-or-later
package io.github.gabriewg.poltergeist

import android.content.SharedPreferences
import org.json.JSONArray
import org.json.JSONObject

/**
 * Teclas aceitas pelo servidor (`wininput.VK` + letras/digitos ASCII) e botoes
 * de mouse aceitos pelo protocolo. O editor da Fase 3 so' oferece estes nomes,
 * entao nada que ele salva e' recusado pelo PC.
 */
object GamepadKeys {
    val LETTERS: List<String> = ('a'..'z').map { it.toString() }
    val DIGITS: List<String> = ('0'..'9').map { it.toString() }
    val SPECIAL: List<String> = listOf(
        "space", "esc", "tab", "enter", "backspace", "delete", "insert",
        "home", "end", "pageup", "pagedown", "left", "up", "right", "down",
        "shift", "ctrl", "alt", "capslock", "numlock", "printscreen", "win", "apps",
        "f1", "f2", "f3", "f4", "f5", "f6", "f7", "f8", "f9", "f10", "f11", "f12"
    )
    val ALL: List<String> = LETTERS + DIGITS + SPECIAL
    val MOUSE: List<String> = listOf("left", "right", "middle")

    fun normalize(value: String): String? {
        val key = value.trim().lowercase()
        return if (key in ALL) key else null
    }

    /** Nome amigavel para o seletor de teclas do editor. */
    fun display(key: String): String = when (key) {
        "space" -> "Espaço"
        "esc" -> "Esc"
        "tab" -> "Tab"
        "enter" -> "Enter"
        "backspace" -> "Backspace"
        "delete" -> "Delete"
        "insert" -> "Insert"
        "home" -> "Home"
        "end" -> "End"
        "pageup" -> "Page Up"
        "pagedown" -> "Page Down"
        "left" -> "Seta esquerda"
        "up" -> "Seta cima"
        "right" -> "Seta direita"
        "down" -> "Seta baixo"
        "shift" -> "Shift"
        "ctrl" -> "Ctrl"
        "alt" -> "Alt"
        "capslock" -> "Caps Lock"
        "numlock" -> "Num Lock"
        "printscreen" -> "Print Screen"
        "win" -> "Win"
        "apps" -> "Menu"
        else -> key.uppercase()
    }
}

/**
 * Um botao do gamepad de toque. O tipo define o evento nativo enviado ao PC:
 *  - "key":     segura a tecla [key] enquanto o dedo esta' no botao
 *  - "mouse":   segura o botao [mouse] ("left"/"right"/"middle")
 *  - "taphold": toque curto manda [key]; segurar por [holdMs] segura [holdKey]
 *
 * Fase 3: o editor do overlay pode mover (x/y normalizados na tela), redimensionar
 * (scale sobre o raio padrao), renomear, remapear e ocultar (hidden) cada botao.
 */
data class GamepadButton(
    val id: String,
    val label: String,
    val type: String,
    val key: String = "",
    val mouse: String = "",
    val holdKey: String = "",
    val holdMs: Long = 400L,
    val x: Float? = null,
    val y: Float? = null,
    val scale: Float = 1f,
    val hidden: Boolean = false
) {
    fun toJson(): JSONObject = JSONObject()
        .put("id", id)
        .put("label", label)
        .put("type", type)
        .apply {
            if (key.isNotEmpty()) put("key", key)
            if (mouse.isNotEmpty()) put("mouse", mouse)
            if (holdKey.isNotEmpty()) {
                put("holdKey", holdKey)
                put("holdMs", holdMs)
            }
            if (x != null && y != null) {
                put("x", x.toDouble())
                put("y", y.toDouble())
            }
            if (scale != 1f) put("scale", scale.toDouble())
            if (hidden) put("hidden", true)
        }

    companion object {
        fun fromJson(o: JSONObject): GamepadButton? {
            val id = o.optString("id", "")
            val label = o.optString("label", "")
            val type = o.optString("type", "")
            if (id.isEmpty() || label.isEmpty()) return null
            if (type != "key" && type != "mouse" && type != "taphold") return null
            val px = if (o.has("x")) o.optDouble("x", Double.NaN) else Double.NaN
            val py = if (o.has("y")) o.optDouble("y", Double.NaN) else Double.NaN
            val hasPos = px.isFinite() && py.isFinite()
            val rawScale = o.optDouble("scale", 1.0)
            val scale = if (rawScale.isFinite()) rawScale.toFloat().coerceIn(0.5f, 2.0f) else 1f
            val mouse = o.optString("mouse", "").trim().lowercase()
            return GamepadButton(
                id = id,
                label = label,
                type = type,
                key = GamepadKeys.normalize(o.optString("key", "")).orEmpty(),
                mouse = if (mouse in GamepadKeys.MOUSE) mouse else "",
                holdKey = GamepadKeys.normalize(o.optString("holdKey", "")).orEmpty(),
                holdMs = o.optLong("holdMs", 400L).coerceIn(150L, 2000L),
                x = if (hasPos) px.toFloat().coerceIn(0f, 1f) else null,
                y = if (hasPos) py.toFloat().coerceIn(0f, 1f) else null,
                scale = scale,
                hidden = o.optBoolean("hidden", false)
            )
        }
    }
}

/** Perfil de controles de um jogo (formato JSON local; a Fase 3 edita o mesmo). */
data class GamepadProfile(
    val id: String,
    val name: String,
    val stickUp: String = "w",
    val stickDown: String = "s",
    val stickLeft: String = "a",
    val stickRight: String = "d",
    val buttons: List<GamepadButton> = emptyList(),
    // Mira (Fase 2): distancia do cursor a partir do centro da janela do jogo,
    // como fracao da altura dela. Ajustavel pelo editor na Fase 3.
    val aimDistance: Float = 0.30f,
    // Fase 3: posicao/tamanho do analogico e transparencia global do overlay.
    val stickX: Float? = null,
    val stickY: Float? = null,
    val stickScale: Float = 1f,
    val opacity: Float = 1f
) {
    fun toJson(): JSONObject {
        val arr = JSONArray()
        for (b in buttons) arr.put(b.toJson())
        val stick = JSONObject()
            .put("up", stickUp)
            .put("down", stickDown)
            .put("left", stickLeft)
            .put("right", stickRight)
        if (stickX != null && stickY != null) {
            stick.put("x", stickX.toDouble())
            stick.put("y", stickY.toDouble())
        }
        if (stickScale != 1f) stick.put("scale", stickScale.toDouble())
        return JSONObject()
            .put("id", id)
            .put("name", name)
            .put("stick", stick)
            .put("aim", JSONObject().put("distance", aimDistance.toDouble()))
            .put("opacity", opacity.toDouble())
            .put("buttons", arr)
    }

    companion object {
        fun fromJson(o: JSONObject): GamepadProfile? {
            val id = o.optString("id", "")
            val name = o.optString("name", "")
            if (id.isEmpty() || name.isEmpty()) return null
            val stick = o.optJSONObject("stick")
            val aim = o.optJSONObject("aim")
            val arr = o.optJSONArray("buttons") ?: JSONArray()
            val buttons = ArrayList<GamepadButton>(arr.length())
            for (i in 0 until arr.length()) {
                val b = arr.optJSONObject(i)?.let { fromJsonButton(it) }
                if (b != null) buttons.add(b)
            }
            fun stickKey(field: String, fallback: String): String =
                GamepadKeys.normalize(stick?.optString(field, "").orEmpty()) ?: fallback
            val sx = if (stick?.has("x") == true) stick.optDouble("x", Double.NaN) else Double.NaN
            val sy = if (stick?.has("y") == true) stick.optDouble("y", Double.NaN) else Double.NaN
            val hasStickPos = sx.isFinite() && sy.isFinite()
            val rawStickScale = stick?.optDouble("scale", 1.0) ?: 1.0
            val stickScale = if (rawStickScale.isFinite()) {
                rawStickScale.toFloat().coerceIn(0.6f, 1.6f)
            } else {
                1f
            }
            val rawAim = aim?.optDouble("distance", 0.30) ?: 0.30
            val aimDistance = if (rawAim.isFinite()) rawAim.toFloat().coerceIn(0.10f, 0.45f) else 0.30f
            val rawOpacity = o.optDouble("opacity", 1.0)
            val opacity = if (rawOpacity.isFinite()) rawOpacity.toFloat().coerceIn(0.35f, 1f) else 1f
            return GamepadProfile(
                id = id,
                name = name,
                stickUp = stickKey("up", "w"),
                stickDown = stickKey("down", "s"),
                stickLeft = stickKey("left", "a"),
                stickRight = stickKey("right", "d"),
                buttons = buttons,
                aimDistance = aimDistance,
                stickX = if (hasStickPos) sx.toFloat().coerceIn(0f, 1f) else null,
                stickY = if (hasStickPos) sy.toFloat().coerceIn(0f, 1f) else null,
                stickScale = stickScale,
                opacity = opacity
            )
        }

        private fun fromJsonButton(o: JSONObject): GamepadButton? =
            GamepadButton.fromJson(o)
    }
}

/**
 * Guarda os perfis no SharedPreferences("poltergeist") do app. Sem conta,
 * sem nuvem: o Hades ja' vem embutido e e' o perfil ativo por padrao.
 */
object GamepadStore {
    const val KEY_PROFILES = "gamepad_profiles"
    const val KEY_ACTIVE = "gamepad_active"
    const val KEY_ENABLED = "gamepad_on"

    const val HADES_ID = "hades"

    /** Mapeamento aprovado da Fase 1 para Hades. */
    fun hades(): GamepadProfile = GamepadProfile(
        id = HADES_ID,
        name = "Hades",
        stickUp = "w",
        stickDown = "s",
        stickLeft = "a",
        stickRight = "d",
        buttons = listOf(
            GamepadButton("attack", "Ataque", "mouse", mouse = "left"),
            GamepadButton("dash", "Dash", "key", key = "space"),
            GamepadButton("special", "Especial", "mouse", mouse = "right"),
            GamepadButton("cast", "Cast", "key", key = "q"),
            GamepadButton("interact", "Interagir", "key", key = "e"),
            GamepadButton("invoke", "Invocar", "key", key = "1"),
            GamepadButton("call", "Chamado/Presente", "taphold", key = "g", holdKey = "f", holdMs = 400L),
            GamepadButton("pause", "Pausa", "key", key = "esc")
        )
    )

    private fun profiles(prefs: SharedPreferences): LinkedHashMap<String, GamepadProfile> {
        val out = LinkedHashMap<String, GamepadProfile>()
        val raw = prefs.getString(KEY_PROFILES, null)
        if (!raw.isNullOrBlank()) {
            try {
                val arr = JSONArray(raw)
                for (i in 0 until arr.length()) {
                    val p = arr.optJSONObject(i)?.let { GamepadProfile.fromJson(it) }
                    if (p != null) out[p.id] = p
                }
            } catch (_: Exception) {
                // JSON corrompido: volta ao perfil embutido sem perder o app.
            }
        }
        return out
    }

    /** Perfil ativo; se ainda nao existe nada salvo, devolve o Hades embutido. */
    fun active(prefs: SharedPreferences): GamepadProfile {
        val all = profiles(prefs)
        val activeId = prefs.getString(KEY_ACTIVE, HADES_ID) ?: HADES_ID
        return all[activeId]
            ?: all[HADES_ID]
            ?: hades()
    }

    /** Grava um perfil (Hades embutido ou editado no overlay da Fase 3). */
    fun save(prefs: SharedPreferences, profile: GamepadProfile, activate: Boolean = false) {
        val all = profiles(prefs)
        all[profile.id] = profile
        val arr = JSONArray()
        for (p in all.values) arr.put(p.toJson())
        val edit = prefs.edit().putString(KEY_PROFILES, arr.toString())
        if (activate) edit.putString(KEY_ACTIVE, profile.id)
        edit.apply()
    }

    /** Mantem a lista de perfis viva no aparelho (Hades + os que o usuario salvar). */
    fun ensureDefaults(prefs: SharedPreferences) {
        if (!prefs.contains(KEY_PROFILES)) {
            save(prefs, hades(), activate = true)
        }
    }

    fun isEnabled(prefs: SharedPreferences): Boolean =
        prefs.getBoolean(KEY_ENABLED, true)

    fun setEnabled(prefs: SharedPreferences, on: Boolean) {
        prefs.edit().putBoolean(KEY_ENABLED, on).apply()
    }
}
