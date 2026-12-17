package app.notracktunes

import android.app.Application
import app.notracktunes.data.Api
import app.notracktunes.data.ServerSettings
import app.notracktunes.data.SettingsRepo
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.stateIn
import okhttp3.OkHttpClient
import java.util.concurrent.TimeUnit

class NttApp : Application() {
    val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    lateinit var settingsRepo: SettingsRepo
        private set
    lateinit var settings: StateFlow<ServerSettings?>
        private set

    /** One HTTP client for API calls and audio streaming. Adds the token only for the configured server. */
    val http: OkHttpClient by lazy {
        OkHttpClient.Builder()
            .connectTimeout(15, TimeUnit.SECONDS)
            .readTimeout(60, TimeUnit.SECONDS)
            .followRedirects(false) // never forward credentials to another host
            .addInterceptor { chain ->
                val req = chain.request()
                val s = settings.value
                val base = s?.let { Api.parseBase(it.baseUrl) }
                val sameServer = base != null && req.url.scheme == base.scheme &&
                    req.url.host == base.host && req.url.port == base.port
                val out = if (sameServer && !s?.token.isNullOrBlank())
                    req.newBuilder().header("Authorization", "Bearer ${s!!.token}").build() else req
                chain.proceed(out)
            }
            .build()
    }

    fun api(): Api? = settings.value?.let { s -> Api.parseBase(s.baseUrl)?.let { Api(it, http) } }

    override fun onCreate() {
        super.onCreate()
        settingsRepo = SettingsRepo(this)
        settings = settingsRepo.settings.stateIn(scope, SharingStarted.Eagerly, null)
    }
}
