package app.notracktunes.playback

import android.net.Uri
import androidx.media3.common.MediaItem
import androidx.media3.common.MediaMetadata
import app.notracktunes.NttApp
import app.notracktunes.data.LocalLibrary
import app.notracktunes.data.Track
import app.notracktunes.data.mediaId
import app.notracktunes.ui.toMediaItem

/**
 * The library as a tree for Android Auto, the system media controls and other media browsers.
 *
 *   root
 *   ├── albums/            ├── album:<name>   → songs
 *   ├── artists/           ├── artist:<name>  → songs
 *   ├── playlists/         ├── playlist:<id>  → songs
 *   ├── downloaded/        → songs saved on this phone (always works offline)
 *   └── phone/             → offline mode: the phone's own music
 */
class Browser(private val app: NttApp) {
    /** Lists each playable item was shown in, so tapping a song in the car queues its whole album/playlist. */
    private val contexts = HashMap<String, List<MediaItem>>()

    fun root(): MediaItem = folder(ROOT, "NoTrackTunes")

    private fun folder(id: String, title: String, sub: String? = null, art: String? = null) = MediaItem.Builder()
        .setMediaId(id)
        .setMediaMetadata(MediaMetadata.Builder().setTitle(title).setSubtitle(sub).setIsBrowsable(true).setIsPlayable(false)
            .setMediaType(MediaMetadata.MEDIA_TYPE_FOLDER_MIXED).apply { art?.let { setArtworkUri(Uri.parse(it)) } }.build())
        .build()

    private fun songs(tracks: List<Track>): List<MediaItem> {
        val api = app.api()
        val items = tracks.map { t ->
            val item = t.toMediaItem()
            val art = if (t.localUri == null && app.downloads.uriFor(t.id) == null) api?.coverUrl(t.id) else null
            if (art == null) item else item.buildUpon().setMediaMetadata(item.mediaMetadata.buildUpon().setArtworkUri(Uri.parse(art)).build()).build()
        }
        items.forEach { contexts[it.mediaId] = items }
        return items
    }

    /** The queue to play when a single song is picked: its list, starting at it. */
    fun expand(item: MediaItem): Pair<List<MediaItem>, Int>? {
        val list = contexts[item.mediaId] ?: return null
        val i = list.indexOfFirst { it.mediaId == item.mediaId }
        return if (i < 0) null else list to i
    }

    suspend fun children(parentId: String): List<MediaItem> {
        val s = app.settings.value
        val api = app.api()
        val offlineOnly = s?.hasServer != true
        return when {
            parentId == ROOT -> buildList {
                if (offlineOnly) add(folder(PHONE, "Music on this phone"))
                else {
                    add(folder(PLAYLISTS, "Playlists")); add(folder(ALBUMS, "Albums")); add(folder(ARTISTS, "Artists"))
                }
                if (app.downloads.ids.value.isNotEmpty()) add(folder(DOWNLOADED, "Downloaded"))
            }
            parentId == PHONE -> songs(LocalLibrary.load(app))
            parentId == DOWNLOADED -> songs(app.downloads.tracks())
            api == null -> emptyList()
            parentId == PLAYLISTS -> api.playlists().map { folder("playlist:${it.id}", it.name, "${it.tracks} songs") }
            parentId == ALBUMS -> api.albums().map { folder("album:${it.album}", it.album, it.artist, api.albumCoverUrl(it.album, it.artist)) }
            parentId == ARTISTS -> api.artists().map { folder("artist:$it", it) }
            parentId.startsWith("playlist:") -> parentId.removePrefix("playlist:").toIntOrNull()?.let { songs(api.playlist(it).tracks) } ?: emptyList()
            parentId.startsWith("album:") -> songs(api.tracks(album = parentId.removePrefix("album:")).sortedWith(compareBy({ it.discNo ?: 0 }, { it.trackNo ?: 0 })))
            parentId.startsWith("artist:") -> songs(api.tracks(artist = parentId.removePrefix("artist:")))
            else -> emptyList()
        }
    }

    suspend fun search(query: String): List<MediaItem> {
        val api = app.api()
        return if (api == null) songs(LocalLibrary.search(LocalLibrary.load(app), query)) else songs(api.tracks(query, limit = 100))
    }

    companion object {
        const val ROOT = "root"
        const val ALBUMS = "albums/"
        const val ARTISTS = "artists/"
        const val PLAYLISTS = "playlists/"
        const val DOWNLOADED = "downloaded/"
        const val PHONE = "phone/"
    }
}
