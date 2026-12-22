package app.notracktunes.data

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

@Serializable
data class Track(
    val id: Int,
    val title: String? = null,
    val artist: String? = null,
    val album: String? = null,
    val albumartist: String? = null,
    val genre: String? = null,
    val year: Int? = null,
    @SerialName("track_no") val trackNo: Int? = null,
    @SerialName("disc_no") val discNo: Int? = null,
    val duration: Double? = null,
    val format: String? = null,
    val plays: Int = 0,
    /** 0 = not rated, 1-5 stars. */
    val rating: Int = 0,
    /** 1 = favourite (❤). */
    val loved: Int = 0,
    /** Metadata → Length (set on the computer): play only from start_time to stop_time, in seconds. */
    @SerialName("start_time") val startTime: Double? = null,
    @SerialName("stop_time") val stopTime: Double? = null,
    /** Set for music stored on this phone (offline mode); never sent to a server. */
    @kotlinx.serialization.Transient val localUri: String? = null,
    /** Folder of a phone file (absolute path), for the Folders view. */
    @kotlinx.serialization.Transient val folder: String? = null,
)

@Serializable
data class Folder(val path: String, val name: String, val root: String = "", val tracks: Int = 0)

/** Id used inside the player: "42" for a server track, "local:42" for a file on this phone. */
/** "42" server song, "local:42" phone file, "ep:42" podcast episode (stored as a negative id). */
val Track.mediaId: String get() = if (localUri != null) "local:$id" else if (id < 0) "ep:${-id}" else id.toString()

@Serializable
data class Radio(val title: String = "Radio", val tracks: List<Track> = emptyList())

@Serializable
data class Resume(val position: Double = 0.0)

@Serializable
data class Position(
    @SerialName("queue_index") val queueIndex: Int? = null,
    val position: Double = 0.0,
    @SerialName("track_id") val trackId: Int? = null,
    val at: Double? = null,
    val device: String? = null,
)

@Serializable
data class Queue(val tracks: List<Track> = emptyList(), val current: Int = 0, val position: Position? = null)

@Serializable
data class Playlist(val id: Int, val name: String, val tracks: Int = 0)

@Serializable
data class SmartPlaylist(val id: Int, val name: String)

@Serializable
data class SmartDetail(val id: Int, val name: String, val tracks: List<Track> = emptyList())

@Serializable
data class PlaylistDetail(val id: Int, val name: String, val tracks: List<Track> = emptyList())

@Serializable
data class Album(val album: String, val artist: String? = null, val year: Int? = null, val tracks: Int = 0,
                 /** Newest song of the album (for "Recently added"). */
                 @SerialName("last_id") val lastId: Int? = null,
                 /** A phone file of this album (its embedded cover is shown). */
                 @kotlinx.serialization.Transient val localUri: String? = null)

@Serializable
data class Status(val version: String, @SerialName("auth_required") val authRequired: Boolean)

@Serializable
data class Stats(
    val tracks: Int = 0,
    val artists: Int = 0,
    val albums: Int = 0,
    @SerialName("library_paths") val libraryPaths: List<String> = emptyList(),
)

@Serializable
internal data class QueueIn(@SerialName("track_ids") val trackIds: List<Int>, val current: Int)

@Serializable
internal data class PositionIn(
    @SerialName("queue_index") val queueIndex: Int,
    val position: Double,
    @SerialName("track_id") val trackId: Int,
)

@Serializable
internal data class PlayIn(@SerialName("track_id") val trackId: Int, val at: Double? = null)

@Serializable
internal data class MergeIn(val base: List<Int>, val new: List<Int>)

@Serializable
data class UploadResult(@SerialName("track_id") val trackId: Int, val duplicate: Boolean = false)

@Serializable
internal data class ListenIn(
    @SerialName("track_id") val trackId: Int,
    @SerialName("played_seconds") val playedSeconds: Double,
    @SerialName("started_at") val startedAt: Double,
)

@Serializable
internal data class ErrorBody(val detail: kotlinx.serialization.json.JsonElement? = null)

@Serializable
internal data class NameIn(val name: String)

@Serializable
internal data class TrackIdsIn(@SerialName("track_ids") val trackIds: List<Int>)

@Serializable
data class NameCount(val name: String, val tracks: Int = 0)

@Serializable
data class SearchResult(
    val artists: List<NameCount> = emptyList(), val albums: List<Album> = emptyList(),
    val genres: List<NameCount> = emptyList(), val playlists: List<Playlist> = emptyList(),
    val smart: List<SmartPlaylist> = emptyList(), val tracks: List<Track> = emptyList(),
    @SerialName("track_count") val trackCount: Int = 0,
)
