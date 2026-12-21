// SPDX-License-Identifier: AGPL-3.0-or-later
package io.github.gabriewg.poltergeist

import android.content.SharedPreferences
import org.json.JSONArray
import org.json.JSONObject

/**
 * Um botao do gamepad de toque. O tipo define o evento nativo enviado ao PC:
 *  - "key":     segura a tecla [key] enquanto o dedo esta' no botao
 *  - "mouse":   segura o botao [mouse] ("left"/"right"/"middle")
 *  - "taphold": toque curto manda [key]; segurar por [holdMs] segura [holdKey]
 */
data class GamepadButton(
    val id: String,
    val label: String,
    val type: String,
    val key: String = "",
    val mouse: String = "",
    val holdKey: String = "",
    val holdMs: Long = 400L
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
        }

    companion object {
        fun fromJson(o: JSONObject): GamepadButton? {
            val id = o.optString("id", "")
            val label = o.optString("label", "")
            val type = o.optString("type", "")
            if (id.isEmpty() || label.isEmpty()) return null
            if (type != "key" && type != "mouse" && type != "taphold") return null
            return GamepadButton(
                id = id,
                label = label,
                type = type,
                key = o.optString("key", ""),
                mouse = o.optString("mouse", ""),
                holdKey = o.optString("holdKey", ""),
                holdMs = o.optLong("holdMs", 400L).coerceIn(150L, 2000L)
            )
        }
    }
}

/** Perfil de controles de um jogo (formato JSON local; Fase 3 edita o mesmo). */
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
    val aimDistance: Float = 0.30f
) {
    fun toJson(): JSONObject {
        val arr = JSONArray()
        for (b in buttons) arr.put(b.toJson())
        return JSONObject()
            .put("id", id)
            .put("name", name)
            .put("stick", JSONObject()
                .put("up", stickUp)
                .put("down", stickDown)
                .put("left", stickLeft)
                .put("right", stickRight))
            .put("aim", JSONObject().put("distance", aimDistance.toDouble()))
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
            return GamepadProfile(
                id = id,
                name = name,
                stickUp = stick?.optString("up", "w")?.takeIf { it.isNotEmpty() } ?: "w",
                stickDown = stick?.optString("down", "s")?.takeIf { it.isNotEmpty() } ?: "s",
                stickLeft = stick?.optString("left", "a")?.takeIf { it.isNotEmpty() } ?: "a",
                stickRight = stick?.optString("right", "d")?.takeIf { it.isNotEmpty() } ?: "d",
                buttons = buttons,
                aimDistance = (aim?.optDouble("distance", 0.30) ?: 0.30)
                    .toFloat().coerceIn(0.10f, 0.45f)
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

    /** Grava um perfil (usado agora para persistir o Hades e na Fase 3 pelo editor). */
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
