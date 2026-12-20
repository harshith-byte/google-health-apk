package app.healthtracker.ui

import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import kotlin.math.roundToInt

fun kcalText(value: Double): String = "${value.roundToInt()} kcal"

fun gramsText(value: Double): String = "${value.roundToInt()} g"

/** "08:30" in the phone's time zone, or the original text when it cannot be read. */
fun timeText(eatenAt: String, zone: ZoneId = ZoneId.systemDefault()): String =
    try {
        OffsetDateTime.parse(eatenAt)
            .atZoneSameInstant(zone)
            .format(DateTimeFormatter.ofPattern("HH:mm"))
    } catch (error: java.time.format.DateTimeParseException) {
        eatenAt
    }

/** "breakfast" becomes "Breakfast". */
fun mealTypeText(mealType: String): String = mealType.replaceFirstChar { it.uppercase() }
