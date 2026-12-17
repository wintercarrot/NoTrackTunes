package app.notracktunes.data

import android.content.Context
import androidx.datastore.preferences.core.booleanPreferencesKey
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.map

private val Context.dataStore by preferencesDataStore(name = "settings")

/** Either connected to a server (baseUrl set) or offline mode with the phone's own music (localOnly). */
data class ServerSettings(val baseUrl: String, val token: String?, val localOnly: Boolean = false, val pin: String? = null) {
    val hasServer get() = baseUrl.isNotBlank()
    val configured get() = hasServer || localOnly
}

class SettingsRepo(private val context: Context) {
    private val urlKey = stringPreferencesKey("base_url")
    private val tokenKey = stringPreferencesKey("token_enc")
    private val localKey = booleanPreferencesKey("local_only")
    private val pinKey = stringPreferencesKey("cert_pin")

    val settings: Flow<ServerSettings> = context.dataStore.data.map { p ->
        ServerSettings(p[urlKey] ?: "", p[tokenKey]?.let { SecureStore.decrypt(it) }, p[localKey] ?: false, p[pinKey])
    }

    suspend fun save(baseUrl: String, token: String?, pin: String? = null) {
        context.dataStore.edit { p ->
            p[urlKey] = baseUrl
            if (pin == null) p.remove(pinKey) else p[pinKey] = pin
            p.remove(localKey)
            if (token.isNullOrBlank()) p.remove(tokenKey) else p[tokenKey] = SecureStore.encrypt(token)
        }
    }

    suspend fun useLocalOnly() {
        context.dataStore.edit { it.clear(); it[localKey] = true }
    }

    suspend fun clear() {
        context.dataStore.edit { it.clear() }
    }
}
