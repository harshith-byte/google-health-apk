package app.healthtracker.data

import kotlinx.serialization.json.Json
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import retrofit2.Retrofit
import retrofit2.converter.kotlinx.serialization.asConverterFactory
import java.util.concurrent.TimeUnit

/** Builds the only object that talks to the backend. The app calls nothing else. */
object ApiFactory {
    val json = Json { ignoreUnknownKeys = true }

    /**
     * Returns a client for [baseUrl] that sends [token] as a bearer token.
     * Throws IllegalArgumentException when [baseUrl] is not an http(s) address.
     * There is deliberately no request logging: bodies hold health data.
     */
    fun create(baseUrl: String, token: String): HealthApi {
        val client = OkHttpClient.Builder()
            .connectTimeout(15, TimeUnit.SECONDS)
            // Photo recognition calls the Claude API, so allow time for it.
            .readTimeout(90, TimeUnit.SECONDS)
            .addInterceptor { chain ->
                chain.proceed(
                    chain.request().newBuilder()
                        .header("Authorization", "Bearer $token")
                        .build(),
                )
            }
            .build()
        return Retrofit.Builder()
            .baseUrl(normaliseBaseUrl(baseUrl))
            .client(client)
            .addConverterFactory(json.asConverterFactory("application/json".toMediaType()))
            .build()
            .create(HealthApi::class.java)
    }

    /** Trims spaces, requires http:// or https://, and ends the address with a slash. */
    fun normaliseBaseUrl(raw: String): String {
        val url = raw.trim()
        require(url.startsWith("http://") || url.startsWith("https://")) {
            "The server address must start with http:// or https://"
        }
        return if (url.endsWith("/")) url else "$url/"
    }
}
