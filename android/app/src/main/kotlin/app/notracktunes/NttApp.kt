package app.notracktunes

import android.app.Application
import app.notracktunes.data.Api
import app.notracktunes.data.LiveClient
import app.notracktunes.data.NetPolicy
import app.notracktunes.data.ServerSettings
import app.notracktunes.data.SettingsRepo
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.first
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
        val pin = { settings.value?.pin }
        val trust = app.notracktunes.data.Pinning.PinnedTrust(pin)
        OkHttpClient.Builder()
            .sslSocketFactory(app.notracktunes.data.Pinning.socketFactory(trust), trust)
            .hostnameVerifier(app.notracktunes.data.Pinning.hostnameVerifier(
                okhttp3.internal.tls.OkHostnameVerifier, { settings.value?.let { Api.parseBase(it.baseUrl)?.host } }, pin))
            .connectTimeout(15, TimeUnit.SECONDS)
            .readTimeout(60, TimeUnit.SECONDS)
            .followRedirects(false) // never forward credentials to another host
            .addInterceptor { chain ->
                val req = chain.request()
                if (!NetPolicy.cleartextAllowed(req.url)) {
                    // Belt and braces: the network config permits http so private IPs work; block it for anything public.
                    throw java.io.IOException("CLEARTEXT to a public address is not allowed: use https://")
                }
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

    val live: LiveClient by lazy { LiveClient(http.newBuilder().readTimeout(0, TimeUnit.SECONDS).pingInterval(30, TimeUnit.SECONDS).build()) }

    val lyrics: app.notracktunes.data.LyricsStore by lazy { app.notracktunes.data.LyricsStore(this) }

    val outbox: app.notracktunes.data.Outbox by lazy { app.notracktunes.data.Outbox(this) }

    val downloads: app.notracktunes.data.Downloads by lazy { app.notracktunes.data.Downloads(this, http) }

    /** Sonos speakers the phone controls itself (no server needed). */
    val sonos: app.notracktunes.playback.SonosDirect by lazy { app.notracktunes.playback.SonosDirect(this) }

    /** For background workers: wait until the saved settings are loaded. */
    suspend fun awaitApi(): Api? {
        kotlinx.coroutines.withTimeoutOrNull(5000) { settings.first { it != null } }
        return api()
    }

    fun api(): Api? = settings.value?.let { s -> Api.parseBase(s.baseUrl)?.let { Api(it, http) } }

    override fun onCreate() {
        super.onCreate()
        app.notracktunes.ui.Appearance.load(this)
        app.notracktunes.playback.Alarm.schedule(this)   // keep the wake-up alarm set (e.g. after an update)
        settingsRepo = SettingsRepo(this)
        settings = settingsRepo.settings.stateIn(scope, SharingStarted.Eagerly, null)
    }
}
