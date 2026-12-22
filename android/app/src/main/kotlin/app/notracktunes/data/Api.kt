package app.notracktunes.data

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.io.IOException
import java.security.cert.CertificateException
import javax.net.ssl.SSLException
import javax.net.ssl.SSLHandshakeException

class ApiException(message: String, val code: Int = 0) : Exception(message)

val json = Json { ignoreUnknownKeys = true; explicitNulls = false }

/** Client for the NoTrackTunes engine API. The token is sent only to the configured server. */
class Api(val base: HttpUrl, private val http: OkHttpClient) {

    fun url(path: String): HttpUrl = base.resolve(path.removePrefix("/")) ?: throw ApiException("Bad path")

    fun streamUrl(trackId: Int): String = url("api/tracks/$trackId/stream").toString()
    fun coverUrl(trackId: Int): String = url("api/tracks/$trackId/cover").toString()
    fun albumCoverUrl(album: String, artist: String?): String = url("api/albums/cover").newBuilder()
        .addQueryParameter("album", album).apply { if (artist != null) addQueryParameter("artist", artist) }.build().toString()

    private suspend inline fun <reified T> call(method: String, path: String, body: String? = null, query: Map<String, String> = emptyMap(),
                                                raw: okhttp3.RequestBody? = null): T =
        withContext(Dispatchers.IO) {
            val u = url(path).newBuilder().apply { query.forEach { (k, v) -> addQueryParameter(k, v) } }.build()
            val reqBody = raw ?: body?.toRequestBody("application/json".toMediaType())
            val req = Request.Builder().url(u).method(method, reqBody ?: if (method == "GET") null else "".toRequestBody()).build()
            try {
                http.newCall(req).execute().use { resp ->
                    val text = resp.body.string()
                    if (!resp.isSuccessful) {
                        val detail = runCatching { json.decodeFromString<ErrorBody>(text).detail }.getOrNull()
                        val msg = (detail as? JsonPrimitive)?.contentOrNull
                            ?: when (resp.code) {
                                401 -> "Access token missing or wrong"
                                404 -> "Not available on this server (feature off?)"
                                else -> "Server error (HTTP ${resp.code})"
                            }
                        throw ApiException(msg, resp.code)
                    }
                    if (T::class == Unit::class) Unit as T
                    else if (text.isBlank() && T::class == kotlinx.serialization.json.JsonElement::class) kotlinx.serialization.json.JsonNull as T
                    else json.decodeFromString<T>(text)
                }
            } catch (e: ApiException) {
                throw e
            } catch (e: SSLHandshakeException) {
                throw ApiException("The server's certificate isn't trusted by this phone. Pair by QR code (⚙ Settings → Encrypted access on your computer), or use a certificate from Tailscale/Let's Encrypt.")
            } catch (e: SSLException) {
                throw ApiException("Secure connection failed: ${e.message}")
            } catch (e: CertificateException) {
                if ("paired" in (e.message ?: "")) throw ApiException("This isn't the server you paired with (its certificate changed). If you reset it, pair again.")
                throw ApiException("Certificate problem: ${e.message}")
            } catch (e: IOException) {
                val m = e.message ?: ""
                throw ApiException(
                    if ("CLEARTEXT" in m || "cleartext" in m) "Use https:// for this address (plain http only works with IP addresses on your home network or VPN)"
                    else "Couldn't reach the server: ${e.message ?: e.javaClass.simpleName}"
                )
            }
        }

    suspend fun status(): Status = call("GET", "api/status")
    /** Does the server answer at all, within a few seconds? (Away from home the normal timeout is far too long.) */
    suspend fun reachable(): Boolean = withContext(Dispatchers.IO) {
        runCatching {
            http.newBuilder().callTimeout(4, java.util.concurrent.TimeUnit.SECONDS).build()
                .newCall(Request.Builder().url(url("api/status")).build()).execute().use { true }
        }.getOrDefault(false)
    }
    /** Untyped access for the tool screens (downloads, tagging, duplicates, import, smart editor). */
    suspend fun raw(method: String, path: String, body: kotlinx.serialization.json.JsonElement? = null,
                    query: Map<String, String> = emptyMap()): kotlinx.serialization.json.JsonElement =
        call(method, path, body?.toString(), query)
    suspend fun stats(): Stats = call("GET", "api/library/stats")
    suspend fun features(): Map<String, Boolean> = call("GET", "api/features")
    suspend fun tracks(q: String? = null, album: String? = null, artist: String? = null, limit: Int = 2000, offset: Int = 0,
                       genre: String? = null): List<Track> =
        call("GET", "api/tracks", query = buildMap {
            if (!q.isNullOrBlank()) put("q", q)
            if (album != null) put("album", album)
            if (artist != null) put("artist", artist)
            if (genre != null) put("genre", genre)
            put("limit", limit.toString())
            if (offset > 0) put("offset", offset.toString())
        })
    /** Every track, page by page (the server returns at most 5000 per request). */
    suspend fun allTracks(): List<Track> {
        val out = ArrayList<Track>()
        while (true) {
            val page = tracks(limit = 5000, offset = out.size)
            out += page
            if (page.size < 5000) return out
        }
    }
    suspend fun albums(): List<Album> = call("GET", "api/albums")
    suspend fun playlists(): List<Playlist> = call("GET", "api/playlists")
    suspend fun search(q: String): SearchResult = call("GET", "api/search", query = mapOf("q" to q))
    suspend fun lyrics(trackId: Int, online: Boolean = false): Lyrics =
        call("GET", "api/tracks/$trackId/lyrics", query = if (online) mapOf("online" to "true") else emptyMap())
    suspend fun smartPlaylists(): List<SmartPlaylist> = call("GET", "api/smart")
    suspend fun smart(id: Int): SmartDetail = call("GET", "api/smart/$id")
    suspend fun artists(): List<String> = call("GET", "api/artists")
    suspend fun folders(): List<Folder> = call("GET", "api/folders")
    suspend fun rate(trackId: Int, rating: Int? = null, loved: Boolean? = null): kotlinx.serialization.json.JsonElement =
        call("PUT", "api/tracks/$trackId/rating", kotlinx.serialization.json.buildJsonObject {
            rating?.let { put("rating", kotlinx.serialization.json.JsonPrimitive(it)) }
            loved?.let { put("loved", kotlinx.serialization.json.JsonPrimitive(it)) }
        }.toString())
    suspend fun favourites(): List<Track> = call("GET", "api/favourites")
    suspend fun continueListening(): List<Track> = call("GET", "api/resume")
    suspend fun radio(trackId: Int? = null, artist: String? = null, genre: String? = null, exclude: List<Int> = emptyList(), limit: Int = 50): Radio =
        call("GET", "api/radio", query = buildMap {
            trackId?.let { put("track_id", it.toString()) }; artist?.let { put("artist", it) }; genre?.let { put("genre", it) }
            if (exclude.isNotEmpty()) put("exclude", exclude.takeLast(300).joinToString(","))
            put("limit", limit.toString())
        })
    suspend fun resume(trackId: Int): Resume = call("GET", "api/tracks/$trackId/resume")
    suspend fun saveResume(trackId: Int, position: Double): kotlinx.serialization.json.JsonElement =
        call("PUT", "api/tracks/$trackId/resume", """{"position":$position}""")
    suspend fun saveEpisodePosition(episodeId: Int, position: Double): kotlinx.serialization.json.JsonElement =
        call("PUT", "api/podcasts/episodes/$episodeId/position", """{"position":$position}""")
    fun episodeStreamUrl(episodeId: Int): String = url("api/podcasts/episodes/$episodeId/stream").toString()
    suspend fun folderTracks(path: String): List<Track> = call("GET", "api/tracks", query = mapOf("folder" to path, "limit" to "5000"))
    suspend fun genres(): List<String> = call("GET", "api/genres")
    suspend fun createPlaylist(name: String): PlaylistDetail =
        call("POST", "api/playlists", json.encodeToString(NameIn.serializer(), NameIn(name)))
    suspend fun renamePlaylist(id: Int, name: String): PlaylistDetail =
        call("PATCH", "api/playlists/$id", json.encodeToString(NameIn.serializer(), NameIn(name)))
    suspend fun deletePlaylist(id: Int): Unit = call("DELETE", "api/playlists/$id")
    suspend fun setPlaylistTracks(id: Int, ids: List<Int>): PlaylistDetail =
        call("PUT", "api/playlists/$id/tracks", json.encodeToString(TrackIdsIn.serializer(), TrackIdsIn(ids)))
    suspend fun addToPlaylist(id: Int, ids: List<Int>): PlaylistDetail =
        call("POST", "api/playlists/$id/tracks", json.encodeToString(TrackIdsIn.serializer(), TrackIdsIn(ids)))
    suspend fun playlist(id: Int): PlaylistDetail = call("GET", "api/playlists/$id")
    suspend fun queue(): Queue = call("GET", "api/queue")
    suspend fun setQueue(ids: List<Int>, current: Int): Queue =
        call("PUT", "api/queue", json.encodeToString(QueueIn.serializer(), QueueIn(ids, current)))
    suspend fun setPosition(index: Int, seconds: Double, trackId: Int): Unit =
        call("PUT", "api/queue/position", json.encodeToString(PositionIn.serializer(), PositionIn(index, seconds, trackId)))
    suspend fun recordPlay(trackId: Int, at: Double? = null): Unit =
        call("POST", "api/plays", json.encodeToString(PlayIn.serializer(), PlayIn(trackId, at)))
    suspend fun upload(filename: String, body: okhttp3.RequestBody): UploadResult =
        call("POST", "api/library/upload", query = mapOf("filename" to filename), raw = body)
    suspend fun mergePlaylist(id: Int, base: List<Int>, new: List<Int>): PlaylistDetail =
        call("POST", "api/playlists/$id/merge", json.encodeToString(MergeIn.serializer(), MergeIn(base, new)))
    suspend fun listen(trackId: Int, played: Double, startedAt: Double): Unit =
        call("POST", "api/listens", json.encodeToString(ListenIn.serializer(), ListenIn(trackId, played, startedAt)))

    companion object {
        /** Normalize what the user typed: add https://, keep the port, ensure a trailing slash. */
        fun parseBase(input: String): HttpUrl? {
            val t = input.trim().ifEmpty { return null }
            val withScheme = if ("://" in t) t else "https://$t"
            val u = withScheme.toHttpUrlOrNull() ?: return null
            return u.newBuilder().encodedPath("/").query(null).fragment(null).build()
        }
    }
}
