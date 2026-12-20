package app.healthtracker

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import app.healthtracker.ui.HealthTrackerTheme
import app.healthtracker.ui.MainViewModel
import app.healthtracker.ui.SettingsScreen
import app.healthtracker.ui.TodayScreen

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContent {
            HealthTrackerTheme {
                App()
            }
        }
    }
}

@Composable
private fun App(viewModel: MainViewModel = viewModel()) {
    val configured by viewModel.configured.collectAsStateWithLifecycle()
    val today by viewModel.today.collectAsStateWithLifecycle()
    val settingsState by viewModel.settingsState.collectAsStateWithLifecycle()
    var showSettings by rememberSaveable { mutableStateOf(false) }

    if (!configured || showSettings) {
        SettingsScreen(
            initialUrl = viewModel.savedUrl,
            initialToken = viewModel.savedToken,
            state = settingsState,
            onSave = { url, token -> viewModel.saveSettings(url, token) { showSettings = false } },
            onEdit = viewModel::clearSettingsError,
            // On first run there is nothing to go back to.
            onClose = if (configured) ({ showSettings = false }) else null,
        )
    } else {
        TodayScreen(
            state = today,
            onRefresh = viewModel::refreshToday,
            onOpenSettings = { showSettings = true },
        )
    }
}
