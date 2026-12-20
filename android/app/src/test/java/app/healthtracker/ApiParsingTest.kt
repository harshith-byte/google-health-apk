package app.healthtracker

import app.healthtracker.data.ApiFactory
import app.healthtracker.data.MealsForDay
import app.healthtracker.data.messageForStatus
import app.healthtracker.ui.gramsText
import app.healthtracker.ui.kcalText
import app.healthtracker.ui.mealTypeText
import app.healthtracker.ui.timeText
import java.time.ZoneId
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class ApiParsingTest {
    // The shape GET /meals returns (MealsForDayOut in backend/app/schemas/meals.py).
    // The values are invented. The extra "unknown_field" checks that new backend fields are ignored.
    private val sample = """
        {
          "date": "2026-12-20",
          "meals": [
            {
              "id": 7,
              "eaten_at": "2026-12-20T07:30:00Z",
              "meal_type": "breakfast",
              "input_method": "photo",
              "note": null,
              "photo_id": null,
              "unknown_field": true,
              "items": [
                {
                  "id": 11, "food_item_id": 3, "name": "Oats", "brand": null,
                  "grams": 60.0, "kcal": 220.5, "protein_g": 8.0, "carbs_g": 36.0,
                  "fat_g": 4.0, "ai_estimated_grams": 55.0
                }
              ],
              "totals": {"kcal": 220.5, "protein_g": 8.0, "carbs_g": 36.0, "fat_g": 4.0}
            }
          ],
          "totals": {"kcal": 220.5, "protein_g": 8.0, "carbs_g": 36.0, "fat_g": 4.0}
        }
    """.trimIndent()

    @Test
    fun parsesAMealsResponse() {
        val day = ApiFactory.json.decodeFromString<MealsForDay>(sample)
        assertEquals("2026-12-20", day.date)
        assertEquals(1, day.meals.size)
        assertEquals(55.0, day.meals[0].items[0].aiEstimatedGrams)
        assertEquals(36.0, day.totals.carbsG, 0.0)
    }

    @Test
    fun baseUrlGetsATrailingSlash() {
        assertEquals("https://x.example/", ApiFactory.normaliseBaseUrl(" https://x.example "))
        assertEquals("http://10.0.0.5:8000/", ApiFactory.normaliseBaseUrl("http://10.0.0.5:8000/"))
    }

    @Test
    fun baseUrlWithoutSchemeIsRejected() {
        val failed = runCatching { ApiFactory.normaliseBaseUrl("health.example.com") }
        assertTrue(failed.exceptionOrNull() is IllegalArgumentException)
    }

    @Test
    fun statusMessagesAreReadable() {
        assertTrue(messageForStatus(401).contains("token"))
        assertTrue(messageForStatus(503).contains("503"))
    }

    @Test
    fun formatsNumbersAndTimes() {
        assertEquals("221 kcal", kcalText(220.5))
        assertEquals("60 g", gramsText(60.2))
        assertEquals("Breakfast", mealTypeText("breakfast"))
        assertEquals("08:30", timeText("2026-12-20T07:30:00Z", ZoneId.of("Europe/Berlin")))
        assertEquals("not a time", timeText("not a time"))
    }
}
