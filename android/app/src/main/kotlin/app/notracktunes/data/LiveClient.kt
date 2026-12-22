package app.notracktunes.data

import android.os.Handler
import android.os.Looper
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import okhttp3.HttpUrl
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener

data class LiveState(
    val trackId: Int? = null,
    val title: String? = null, val artist: String? = null, val position: Double = 0.0,
    val duration: Double = 0.0, val paused: Boolean = true, val updated: Double = 0.0, val volume: Double? = null,
    val error: String? = null,
)

data class LivePlayer(val id: String, val name: String, val kind: String, val state: LiveState) {
    val isSpeakers get() = kind == "multiroom" || kind == "sonos"
}

data class LiveCommand(val action: String, val position: Double?, val volume: Double?, val queueIndex: Int?, val autoplay: Boolean)

/**
 * Connection to the server's live hub (/api/live): this phone shows up as a player that your
 * other devices can control, and it can control them. Reconnects with backoff.
 */
class LiveClient(private val http: OkHttpClient) {
    private val main = Handler(Looper.getMainLooper())
    private var ws: WebSocket? = null
    private var target: HttpUrl? = null
    private var retryMs = 1000L
    private var lastState: JsonObject? = null

    private val _players = MutableStateFlow<List<LivePlayer>>(emptyList())
    val players: StateFlow<List<LivePlayer>> = _players
    // Server players + Sonos speakers this phone controls itself (ids "direct:…", see SonosDirect).
    @Volatile private var serverPlayers: List<LivePlayer> = emptyList()
    @Volatile private var directPlayers: List<LivePlayer> = emptyList()
    private fun publish() { _players.value = serverPlayers + directPlayers }
    fun setDirect(list: List<LivePlayer>) { directPlayers = list; publish() }
    /** Commands for "direct:" players go here instead of the server. */
    var onDirectCommand: ((String, LiveCommand) -> Unit)? = null
    private val _me = MutableStateFlow<String?>(null)
    val me: StateFlow<String?> = _me

    /** Called on the main thread for commands sent to this phone. */
    /** The server noticed new/changed music in its folders. */
    @Volatile var onLibraryChanged: (() -> Unit)? = null
    var onCommand: ((LiveCommand) -> Unit)? = null

    fun start(base: HttpUrl, deviceName: String) {
        val url = base.newBuilder().addPathSegments("api/live")
            .addQueryParameter("name", deviceName.take(60)).addQueryParameter("kind", "phone").build()
        if (url == target && ws != null) return
        stop()
        target = url
        connect()
    }

    fun stop() {
        target = null
        main.removeCallbacksAndMessages(null)
        ws?.close(1000, null); ws = null
        serverPlayers = emptyList(); publish(); _me.value = null
    }

    private fun connect() {
        val url = target ?: return
        ws = http.newWebSocket(Request.Builder().url(url).build(), object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) {
                retryMs = 1000
                lastState?.let { webSocket.send(it.toString()) }
            }
            override fun onMessage(webSocket: WebSocket, text: String) = handle(text)
            override fun onClosed(webSocket: WebSocket, code: Int, reason: String) = retry(webSocket)
            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) = retry(webSocket)
        })
    }

    private fun retry(socket: WebSocket) {
        main.post {
            if (socket !== ws || target == null) return@post
            ws = null; serverPlayers = emptyList(); publish()
            main.postDelayed({ if (ws == null) connect() }, retryMs)
            retryMs = (retryMs * 2).coerceAtMost(30_000)
        }
    }

    private fun handle(text: String) {
        val m = runCatching { json.parseToJsonElement(text).jsonObject }.getOrNull() ?: return
        fun str(k: String, o: JsonObject = m) = runCatching { o[k]?.jsonPrimitive?.content }.getOrNull()
        fun num(k: String, o: JsonObject) = runCatching { o[k]?.jsonPrimitive?.doubleOrNull }.getOrNull()
        when (str("type")) {
            "welcome" -> _me.value = str("player_id")
            "library" -> main.post { onLibraryChanged?.invoke() }
            "players" -> { serverPlayers = runCatching {
                m["players"]!!.jsonArray.map { e ->
                    val p = e.jsonObject
                    val s = p["state"]?.jsonObject ?: JsonObject(emptyMap())
                    LivePlayer(str("id", p) ?: "", str("name", p) ?: "?", str("kind", p) ?: "browser",
                        LiveState(runCatching { s["track_id"]?.jsonPrimitive?.intOrNull }.getOrNull(), str("title", s), str("artist", s), num("position", s) ?: 0.0, num("duration", s) ?: 0.0,
                            runCatching { s["paused"]?.jsonPrimitive?.booleanOrNull }.getOrNull() ?: true, num("updated", s) ?: 0.0,
                            num("volume", s), str("error", s)))
                }
            }.getOrDefault(emptyList()); publish() }
            "command" -> {
                val cmd = LiveCommand(str("action") ?: return, num("position", m), num("volume", m),
                    runCatching { m["queue_index"]?.jsonPrimitive?.intOrNull }.getOrNull(),
                    runCatching { m["autoplay"]?.jsonPrimitive?.booleanOrNull }.getOrNull() ?: true)
                main.post { onCommand?.invoke(cmd) }
            }
        }
    }

    fun reportState(trackId: Int?, title: String?, artist: String?, album: String?, position: Double,
                    duration: Double, paused: Boolean, volume: Double, queueIndex: Int) {
        val st = buildJsonObject {
            put("type", "state")
            put("state", buildJsonObject {
                trackId?.let { put("track_id", it) }
                title?.let { put("title", it) }; artist?.let { put("artist", it) }; album?.let { put("album", it) }
                put("position", position); put("duration", duration); put("paused", paused)
                put("volume", volume); put("queue_index", queueIndex)
            })
        }
        lastState = st
        ws?.send(st.toString())
    }

    fun command(target: String, action: String, position: Double? = null, volume: Double? = null,
                queueIndex: Int? = null, autoplay: Boolean = true) {
        if (target.startsWith("direct:")) {
            onDirectCommand?.invoke(target, LiveCommand(action, position, volume, queueIndex, autoplay)); return
        }
        ws?.send(buildJsonObject {
            put("type", "command"); put("target", target); put("action", action)
            queueIndex?.let { put("queue_index", it); put("autoplay", autoplay) }
            position?.let { put("position", it) }
            volume?.let { put("volume", it.coerceIn(0.0, 1.0)) }
        }.toString())
    }

    fun transfer(source: String, target: String) {
        ws?.send(buildJsonObject { put("type", "transfer"); put("source", source); put("target", target) }.toString())
    }
}
