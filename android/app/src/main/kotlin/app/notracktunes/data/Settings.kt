package app.notracktunes.data

import android.content.Context
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.map

private val Context.dataStore by preferencesDataStore(name = "settings")

data class ServerSettings(val baseUrl: String, val token: String?) {
    val configured get() = baseUrl.isNotBlank()
}

class SettingsRepo(private val context: Context) {
    private val urlKey = stringPreferencesKey("base_url")
    private val tokenKey = stringPreferencesKey("token_enc")

    val settings: Flow<ServerSettings> = context.dataStore.data.map { p ->
        ServerSettings(p[urlKey] ?: "", p[tokenKey]?.let { SecureStore.decrypt(it) })
    }

    suspend fun save(baseUrl: String, token: String?) {
        context.dataStore.edit { p ->
            p[urlKey] = baseUrl
            if (token.isNullOrBlank()) p.remove(tokenKey) else p[tokenKey] = SecureStore.encrypt(token)
        }
    }

    suspend fun clear() {
        context.dataStore.edit { it.clear() }
    }
}
