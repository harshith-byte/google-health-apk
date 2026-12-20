package app.healthtracker.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.Card
import androidx.compose.material3.CenterAlignedTopAppBar
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import app.healthtracker.data.Meal
import app.healthtracker.data.Totals

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun TodayScreen(
    state: TodayState,
    onRefresh: () -> Unit,
    onOpenSettings: () -> Unit,
) {
    Scaffold(
        topBar = {
            CenterAlignedTopAppBar(
                title = { Text("Today") },
                actions = { TextButton(onClick = onOpenSettings) { Text("Settings") } },
            )
        },
    ) { padding ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding)
                .padding(horizontal = 16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            if (state.loading) {
                LinearProgressIndicator(modifier = Modifier.fillMaxWidth())
            }
            if (state.error != null) {
                Text(state.error, color = MaterialTheme.colorScheme.error)
                TextButton(onClick = onRefresh) { Text("Try again") }
            }
            state.day?.let { day ->
                TotalsCard(day.totals)
                if (day.meals.isEmpty()) {
                    Text("No meals logged today.", style = MaterialTheme.typography.bodyMedium)
                } else {
                    LazyColumn(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        items(day.meals, key = { it.id }) { meal -> MealCard(meal) }
                    }
                }
            }
        }
    }
}

@Composable
private fun TotalsCard(totals: Totals) {
    Card(modifier = Modifier.fillMaxWidth()) {
        Column(modifier = Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(kcalText(totals.kcal), style = MaterialTheme.typography.headlineMedium)
            Row(horizontalArrangement = Arrangement.spacedBy(16.dp)) {
                Text("Protein ${gramsText(totals.proteinG)}")
                Text("Carbs ${gramsText(totals.carbsG)}")
                Text("Fat ${gramsText(totals.fatG)}")
            }
        }
    }
}

@Composable
private fun MealCard(meal: Meal) {
    Card(modifier = Modifier.fillMaxWidth()) {
        Column(modifier = Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
            ) {
                Text(
                    "${mealTypeText(meal.mealType)} · ${timeText(meal.eatenAt)}",
                    style = MaterialTheme.typography.titleSmall,
                )
                Text(kcalText(meal.totals.kcal), style = MaterialTheme.typography.titleSmall)
            }
            // A "~" marks grams that came from a photo estimate and were not weighed.
            meal.items.forEach { item ->
                val approximate = if (item.aiEstimatedGrams != null) "~" else ""
                Text(
                    "${item.name} · $approximate${gramsText(item.grams)}",
                    style = MaterialTheme.typography.bodyMedium,
                )
            }
        }
    }
}
