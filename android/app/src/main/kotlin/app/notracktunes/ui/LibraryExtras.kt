package app.notracktunes.ui

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.provider.MediaStore
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.IntentSenderRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.GridItemSpan
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.Sort
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import app.notracktunes.data.Album
import app.notracktunes.data.Track

// ---------------------------------------------------------------- sorting (remembered per list kind)

enum class SongSort(val label: String) {
    Default("Artist & album"), Title("Title"), Artist("Artist"), Album("Album"), Year("Year"),
    Duration("Length"), Recent("Recently added"), Plays("Most played"), Rating("Rating & favourites")
}

enum class AlbumSort(val label: String) { Artist("Artist"), Title("Title"), Year("Year"), Recent("Recently added"), Songs("Number of songs") }

object SortPrefs {
    private fun p(c: Context) = c.getSharedPreferences("library_sort", Context.MODE_PRIVATE)
    fun songs(c: Context) = runCatching { SongSort.valueOf(p(c).getString("songs", "Default")!!) }.getOrDefault(SongSort.Default)
    fun albums(c: Context) = runCatching { AlbumSort.valueOf(p(c).getString("albums", "Artist")!!) }.getOrDefault(AlbumSort.Artist)
    fun desc(c: Context, kind: String) = p(c).getBoolean("$kind.desc", false)
    fun albumGrid(c: Context) = p(c).getBoolean("album_grid", true)
    fun set(c: Context, key: String, v: String) = p(c).edit().putString(key, v).apply()
    fun setBool(c: Context, key: String, v: Boolean) = p(c).edit().putBoolean(key, v).apply()
}

private val ci = String.CASE_INSENSITIVE_ORDER
private fun key(s: String?) = s?.removePrefix("The ")?.removePrefix("the ") ?: "\uFFFF"

fun sortSongs(list: List<Track>, by: SongSort, desc: Boolean): List<Track> {
    val sorted = when (by) {
        SongSort.Default -> return if (desc) list.reversed() else list   // the order the library gives
        SongSort.Title -> list.sortedWith(compareBy(ci) { it.title ?: "\uFFFF" })
        SongSort.Artist -> list.sortedWith(compareBy<Track, String>(ci) { key(it.artist) }.thenBy(ci) { it.album ?: "" }.thenBy { it.trackNo ?: 0 })
        SongSort.Album -> list.sortedWith(compareBy<Track, String>(ci) { it.album ?: "\uFFFF" }.thenBy { it.discNo ?: 0 }.thenBy { it.trackNo ?: 0 })
        SongSort.Year -> list.sortedWith(compareByDescending<Track> { it.year ?: 0 }.thenBy(ci) { it.album ?: "" })
        SongSort.Duration -> list.sortedByDescending { it.duration ?: 0.0 }
        SongSort.Recent -> list.sortedByDescending { it.id }
        SongSort.Plays -> list.sortedByDescending { it.plays }
        SongSort.Rating -> list.sortedWith(compareByDescending<Track> { it.loved }.thenByDescending { it.rating })
    }
    return if (desc) sorted.reversed() else sorted
}

fun sortAlbums(list: List<Album>, by: AlbumSort, desc: Boolean): List<Album> {
    val sorted = when (by) {
        AlbumSort.Artist -> list.sortedWith(compareBy<Album, String>(ci) { key(it.artist) }.thenBy { it.year ?: 0 })
        AlbumSort.Title -> list.sortedWith(compareBy(ci) { it.album })
        AlbumSort.Year -> list.sortedByDescending { it.year ?: 0 }
        AlbumSort.Recent -> list.sortedByDescending { it.lastId ?: 0 }
        AlbumSort.Songs -> list.sortedByDescending { it.tracks }
    }
    return if (desc) sorted.reversed() else sorted
}

/** ⇅ button with the sort choices, a "reverse" switch and optional extra items (e.g. grid/list). */
@Composable
fun <T : Enum<T>> SortButton(options: List<Pair<T, String>>, current: T, desc: Boolean, onPick: (T) -> Unit, onReverse: () -> Unit,
                             extra: List<Pair<String, () -> Unit>> = emptyList()) {
    var open by remember { mutableStateOf(false) }
    IconButton(onClick = { open = true }) { Icon(Icons.AutoMirrored.Filled.Sort, "Sort") }
    DropdownMenu(open, { open = false }) {
        Text("Sort by", Modifier.padding(horizontal = 16.dp, vertical = 6.dp), style = MaterialTheme.typography.labelMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant)
        options.forEach { (v, label) ->
            DropdownMenuItem({ Text((if (v == current) "● " else "○ ") + label) }, { open = false; onPick(v) })
        }
        HorizontalDivider()
        DropdownMenuItem({ Text(if (desc) "✓ Reversed order" else "Reverse order") }, { open = false; onReverse() })
        extra.forEach { (l, f) -> DropdownMenuItem({ Text(l) }, { open = false; f() }) }
    }
}

// ---------------------------------------------------------------- album grid

@Composable
fun AlbumGrid(albums: List<Album>, cover: (Album) -> String?, header: @Composable () -> Unit, onOpen: (Album) -> Unit) {
    LazyVerticalGrid(GridCells.Adaptive(150.dp), Modifier.fillMaxSize(), contentPadding = PaddingValues(start = 12.dp, end = 12.dp, bottom = 12.dp),
        horizontalArrangement = Arrangement.spacedBy(12.dp), verticalArrangement = Arrangement.spacedBy(14.dp)) {
        item(span = { GridItemSpan(maxLineSpan) }) { header() }
        items(albums, key = { "${it.album}-${it.artist}" }) { a ->
            Column(Modifier.clickable { onOpen(a) }) {
                Cover(cover(a), Modifier.fillMaxWidth().aspectRatio(1f))
                Spacer(Modifier.height(6.dp))
                Text(a.album, maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.bodyMedium)
                Text(listOfNotNull(a.artist, a.year?.toString()?.take(4)).joinToString(" · "), maxLines = 1, overflow = TextOverflow.Ellipsis,
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
    }
}

// ---------------------------------------------------------------- songs stored on this phone: share, properties, delete

/** File details of a phone song (MediaStore), for the Properties dialog. */
fun phoneFileInfo(c: Context, t: Track): List<Pair<String, String>> {
    val uri = t.localUri?.let(Uri::parse) ?: return emptyList()
    val out = mutableListOf<Pair<String, String>>()
    t.title?.let { out += "Title" to it }; t.artist?.let { out += "Artist" to it }; t.album?.let { out += "Album" to it }
    t.year?.let { out += "Year" to it.toString() }; t.trackNo?.let { out += "Track" to it.toString() }
    t.duration?.let { out += "Length" to "%d:%02d".format(it.toInt() / 60, it.toInt() % 60) }
    runCatching {
        c.contentResolver.query(uri, arrayOf(MediaStore.Audio.Media.DATA, MediaStore.Audio.Media.SIZE, MediaStore.Audio.Media.MIME_TYPE,
            MediaStore.Audio.Media.DATE_ADDED), null, null, null)?.use { cur ->
            if (cur.moveToFirst()) {
                cur.getString(0)?.let { out += "File" to it }
                cur.getLong(1).takeIf { it > 0 }?.let { size ->
                    out += "Size" to "%.1f MB".format(size / 1_048_576.0)
                    t.duration?.takeIf { it > 0 }?.let { out += "Bitrate (avg)" to "${(size * 8 / it / 1000).toInt()} kbps" }
                }
                cur.getString(2)?.let { out += "Type" to it }
                cur.getLong(3).takeIf { it > 0 }?.let { out += "Added" to java.text.DateFormat.getDateInstance().format(java.util.Date(it * 1000)) }
            }
        }
    }
    return out
}

fun sharePhoneFile(c: Context, t: Track) {
    val uri = t.localUri?.let(Uri::parse) ?: return
    val send = Intent(Intent.ACTION_SEND).setType("audio/*").putExtra(Intent.EXTRA_STREAM, uri)
        .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
    c.startActivity(Intent.createChooser(send, t.title ?: "Share song").addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
}

/** Menu entries for a phone file + the dialogs they open. Android itself asks before a file is deleted. */
@Composable
fun phoneFileActions(vm: MainViewModel, t: Track): List<Pair<String, () -> Unit>> {
    if (t.localUri == null) return emptyList()
    val ctx = LocalContext.current
    var props by remember { mutableStateOf(false) }
    var confirm by remember { mutableStateOf(false) }
    val deleter = rememberLauncherForActivityResult(ActivityResultContracts.StartIntentSenderForResult()) {
        if (it.resultCode == Activity.RESULT_OK) vm.phoneMusicChanged()
    }
    if (props) AlertDialog(onDismissRequest = { props = false }, title = { Text("Properties") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                phoneFileInfo(ctx, t).forEach { (k, v) ->
                    Row { Text("$k  ", style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        Text(v, style = MaterialTheme.typography.bodySmall) }
                }
            }
        }, confirmButton = { TextButton(onClick = { props = false }) { Text("Close") } })
    if (confirm) AlertDialog(onDismissRequest = { confirm = false }, title = { Text("Delete from this phone?") },
        text = { Text("“${t.title ?: "This song"}” is removed from the phone's storage. This can't be undone (copies on your server stay).") },
        confirmButton = { TextButton(onClick = {
            confirm = false
            val uri = Uri.parse(t.localUri)
            if (Build.VERSION.SDK_INT >= 30) {
                val pi = MediaStore.createDeleteRequest(ctx.contentResolver, listOf(uri))
                deleter.launch(IntentSenderRequest.Builder(pi.intentSender).build())
            } else {
                val ok = runCatching { ctx.contentResolver.delete(uri, null, null) > 0 }.getOrDefault(false)
                if (ok) vm.phoneMusicChanged() else vm.message = "Android didn't allow deleting this file — use your file manager."
            }
        }) { Text("Delete") } },
        dismissButton = { TextButton(onClick = { confirm = false }) { Text("Cancel") } })
    return listOf(
        "Share…" to { sharePhoneFile(ctx, t) },
        "Properties" to { props = true },
        "Delete from phone…" to { confirm = true },
    )
}

