package app.healthtracker.data

import kotlinx.serialization.SerializationException
import retrofit2.HttpException
import java.io.IOException

/** The outcome of one backend call, with a message that is fit to show on screen. */
sealed interface ApiResult<out T> {
    data class Ok<T>(val value: T) : ApiResult<T>
    data class Failed(val message: String) : ApiResult<Nothing>
}

/** Runs [block] and turns the failures a phone can meet into a readable message. */
suspend fun <T> apiCall(block: suspend () -> T): ApiResult<T> =
    try {
        ApiResult.Ok(block())
    } catch (error: HttpException) {
        ApiResult.Failed(messageForStatus(error.code()))
    } catch (error: IOException) {
        ApiResult.Failed("Cannot reach the server. Check the address and your connection.")
    } catch (error: SerializationException) {
        ApiResult.Failed("The server sent an answer this app version does not understand.")
    } catch (error: IllegalArgumentException) {
        ApiResult.Failed(error.message ?: "The server address is not valid.")
    }

fun messageForStatus(code: Int): String =
    when (code) {
        401 -> "The server rejected the token. Check it in Settings."
        in 500..599 -> "The server had a problem (error $code). Try again in a moment."
        else -> "The server answered with error $code."
    }
