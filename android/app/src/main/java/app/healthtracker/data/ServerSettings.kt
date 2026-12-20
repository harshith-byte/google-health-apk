package app.healthtracker.data

import android.content.Context
import androidx.core.content.edit

/**
 * Where the backend is and the token that unlocks it. Kept in the app's private
 * storage, which other apps cannot read. Backups are off in the manifest.
 */
class ServerSettings(context: Context) {
    private val prefs = context.getSharedPreferences("server", Context.MODE_PRIVATE)

    var baseUrl: String
        get() = prefs.getString(KEY_URL, "") ?: ""
        private set(value) = prefs.edit { putString(KEY_URL, value) }

    var token: String
        get() = prefs.getString(KEY_TOKEN, "") ?: ""
        private set(value) = prefs.edit { putString(KEY_TOKEN, value) }

    val isConfigured: Boolean
        get() = baseUrl.isNotBlank() && token.isNotBlank()

    fun save(baseUrl: String, token: String) {
        this.baseUrl = baseUrl.trim()
        this.token = token.trim()
    }

    private companion object {
        const val KEY_URL = "base_url"
        const val KEY_TOKEN = "token"
    }
}
