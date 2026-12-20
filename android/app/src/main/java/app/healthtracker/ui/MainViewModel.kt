package app.healthtracker.ui

import android.app.Application
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import app.healthtracker.data.ApiFactory
import app.healthtracker.data.ApiResult
import app.healthtracker.data.HealthApi
import app.healthtracker.data.MealsForDay
import app.healthtracker.data.ServerSettings
import app.healthtracker.data.apiCall
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class TodayState(
    val loading: Boolean = false,
    val day: MealsForDay? = null,
    val error: String? = null,
)

data class SettingsState(
    val testing: Boolean = false,
    val error: String? = null,
)

class MainViewModel(application: Application) : AndroidViewModel(application) {
    private val settings = ServerSettings(application)
    private var api: HealthApi? = null

    private val _configured = MutableStateFlow(settings.isConfigured)
    val configured: StateFlow<Boolean> = _configured.asStateFlow()

    private val _today = MutableStateFlow(TodayState())
    val today: StateFlow<TodayState> = _today.asStateFlow()

    private val _settingsState = MutableStateFlow(SettingsState())
    val settingsState: StateFlow<SettingsState> = _settingsState.asStateFlow()

    /** What is saved now, so the Settings screen can show it. */
    val savedUrl: String get() = settings.baseUrl
    val savedToken: String get() = settings.token

    init {
        if (settings.isConfigured) {
            refreshToday()
        }
    }

    /** Checks the address and token against the server, and saves them only if they work. */
    fun saveSettings(baseUrl: String, token: String, onSaved: () -> Unit) {
        if (baseUrl.isBlank() || token.isBlank()) {
            _settingsState.value = SettingsState(error = "Enter both the server address and the token.")
            return
        }
        _settingsState.value = SettingsState(testing = true)
        viewModelScope.launch {
            val candidate = try {
                ApiFactory.create(baseUrl, token.trim())
            } catch (error: IllegalArgumentException) {
                _settingsState.value = SettingsState(error = error.message)
                return@launch
            }
            when (val result = apiCall { candidate.authCheck() }) {
                is ApiResult.Failed -> _settingsState.value = SettingsState(error = result.message)
                is ApiResult.Ok -> {
                    if (result.value.isSuccessful) {
                        settings.save(baseUrl, token)
                        api = candidate
                        _configured.value = true
                        _settingsState.value = SettingsState()
                        refreshToday()
                        onSaved()
                    } else {
                        val code = result.value.code()
                        _settingsState.value = SettingsState(
                            error = app.healthtracker.data.messageForStatus(code),
                        )
                    }
                }
            }
        }
    }

    fun clearSettingsError() {
        _settingsState.update { it.copy(error = null) }
    }

    fun refreshToday() {
        val client = api ?: buildSavedApi() ?: return
        _today.update { it.copy(loading = true, error = null) }
        viewModelScope.launch {
            when (val result = apiCall { client.mealsForDay() }) {
                is ApiResult.Ok -> _today.value = TodayState(day = result.value)
                is ApiResult.Failed -> _today.update { it.copy(loading = false, error = result.message) }
            }
        }
    }

    private fun buildSavedApi(): HealthApi? {
        if (!settings.isConfigured) return null
        return try {
            ApiFactory.create(settings.baseUrl, settings.token).also { api = it }
        } catch (error: IllegalArgumentException) {
            _today.value = TodayState(error = error.message)
            null
        }
    }
}
