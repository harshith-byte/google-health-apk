package app.healthtracker.data

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import retrofit2.Response
import retrofit2.http.GET
import retrofit2.http.Query

// These classes mirror the backend's response models (backend/app/schemas/meals.py).
// If a backend model changes, change the matching class here.

@Serializable
data class Totals(
    val kcal: Double,
    @SerialName("protein_g") val proteinG: Double,
    @SerialName("carbs_g") val carbsG: Double,
    @SerialName("fat_g") val fatG: Double,
)

@Serializable
data class MealItem(
    val id: Long,
    @SerialName("food_item_id") val foodItemId: Long,
    val name: String,
    val brand: String? = null,
    val grams: Double,
    val kcal: Double,
    @SerialName("protein_g") val proteinG: Double,
    @SerialName("carbs_g") val carbsG: Double,
    @SerialName("fat_g") val fatG: Double,
    @SerialName("ai_estimated_grams") val aiEstimatedGrams: Double? = null,
)

@Serializable
data class Meal(
    val id: Long,
    @SerialName("eaten_at") val eatenAt: String,
    @SerialName("meal_type") val mealType: String,
    @SerialName("input_method") val inputMethod: String,
    val note: String? = null,
    @SerialName("photo_id") val photoId: String? = null,
    val items: List<MealItem>,
    val totals: Totals,
)

@Serializable
data class MealsForDay(
    val date: String,
    val meals: List<Meal>,
    val totals: Totals,
)

interface HealthApi {
    /** 204 when the token is valid, 401 when it is not. */
    @GET("auth/check")
    suspend fun authCheck(): Response<Unit>

    /** Meals for one day (YYYY-MM-DD). Without a date the server uses its own today. */
    @GET("meals")
    suspend fun mealsForDay(@Query("date") date: String? = null): MealsForDay
}
