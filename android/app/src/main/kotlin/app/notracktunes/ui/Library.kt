package app.notracktunes.ui

import android.Manifest
import android.content.pm.PackageManager
import android.os.Build
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import app.notracktunes.data.Album
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.lazy.LazyRow
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.automirrored.filled.PlaylistAdd
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Download
import androidx.compose.material.icons.filled.Edit
import androidx.compose.material.icons.filled.KeyboardArrowDown
import androidx.compose.material.icons.filled.KeyboardArrowUp
import androidx.compose.material.icons.filled.MoreVert
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.Search
import androidx.compose.material.icons.filled.Shuffle
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import app.notracktunes.NttApp
import app.notracktunes.data.Track
import app.notracktunes.data.mediaId

// ---------------------------------------------------------------- rows & lists

/** Long-press (or ⋮) menu for a track: queue, playlists, download. */
@Composable
private fun TrackMenu(vm: MainViewModel, player: PlayerConnection, t: Track, expanded: Boolean, onDismiss: () -> Unit,
                      extra: List<Pair<String, () -> Unit>> = emptyList()) {
    var pickPlaylist by remember { mutableStateOf(false) }
    var rating by remember { mutableStateOf(false) }
    if (pickPlaylist) AddToPlaylistDialog(vm, listOf(t)) { pickPlaylist = false }
    if (rating) RatingDialog(t.title ?: "Song", t.rating, { rating = false }) { vm.rate(t, rating = it) }
    val fileActions = phoneFileActions(vm, t)
    DropdownMenu(expanded, onDismiss) {
        DropdownMenuItem({ Text("Play next") }, { onDismiss(); vm.playNext(player, t) })
        DropdownMenuItem({ Text("Add to queue") }, { onDismiss(); vm.addToQueue(player, listOf(t)) })
        DropdownMenuItem({ Text("📻 Start radio") }, { onDismiss(); vm.startRadio(player, t) })
        if (!vm.localOnly && t.localUri == null && vm.serverOnline != false) {
            DropdownMenuItem({ Text(if (t.loved == 1) "Remove from favourites" else "❤ Add to favourites") },
                { onDismiss(); vm.rate(t, loved = t.loved != 1) })
            DropdownMenuItem({ Text(if (t.rating > 0) "Rating: ${"★".repeat(t.rating)}" else "Rate…") }, { onDismiss(); rating = true })
        }
        if (!vm.localOnly) {
            DropdownMenuItem({ Text("Add to playlist…") }, { onDismiss(); pickPlaylist = true })
            DropdownMenuItem({ Text("Download to phone") }, { onDismiss(); vm.download(listOf(t)) })
            if (vm.serverFeatures["tagging"] == true && vm.serverOnline != false)
                DropdownMenuItem({ Text("Edit tags…") }, { onDismiss(); vm.tool = Tool.Tags(t) })
        }
        extra.forEach { (label, fn) -> DropdownMenuItem({ Text(label) }, { onDismiss(); fn() }) }
        fileActions.forEach { (label, fn) -> DropdownMenuItem({ Text(label) }, { onDismiss(); fn() }) }
    }
}

@Composable
fun RatingDialog(title: String, current: Int, onDismiss: () -> Unit, onRate: (Int) -> Unit) {
    androidx.compose.material3.AlertDialog(onDismissRequest = onDismiss, title = { Text(title, maxLines = 2) },
        text = {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceEvenly) {
                (1..5).forEach { k ->
                    Text(if (k <= current) "★" else "☆", Modifier.clickable { onRate(k); onDismiss() }.padding(6.dp),
                        style = MaterialTheme.typography.headlineMedium, color = androidx.compose.ui.graphics.Color(0xFFE0A000))
                }
            }
        },
        confirmButton = { TextButton(onClick = onDismiss) { Text("Close") } },
        dismissButton = { if (current > 0) TextButton(onClick = { onRate(0); onDismiss() }) { Text("Clear") } })
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
fun TrackRow(vm: MainViewModel, player: PlayerConnection, t: Track, playing: Boolean, downloaded: Boolean = false,
             extraActions: List<Pair<String, () -> Unit>> = emptyList(), onClick: () -> Unit) {
    var menu by remember { mutableStateOf(false) }
    Row(Modifier.fillMaxWidth().combinedClickable(onClick = onClick, onLongClick = { menu = true })
        .padding(start = 16.dp, top = 6.dp, bottom = 6.dp), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(t.title ?: "Unknown", maxLines = 1, overflow = TextOverflow.Ellipsis,
                color = if (playing) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurface,
                fontWeight = if (playing) FontWeight.SemiBold else FontWeight.Normal)
            Text(listOfNotNull(t.artist, t.album).joinToString(" — "), maxLines = 1, overflow = TextOverflow.Ellipsis,
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        if (t.loved == 1) Text("❤ ", style = MaterialTheme.typography.bodySmall, color = androidx.compose.ui.graphics.Color(0xFFE0245E))
        if (t.rating > 0) Text("★${t.rating} ", style = MaterialTheme.typography.bodySmall, color = androidx.compose.ui.graphics.Color(0xFFE0A000))
        if (downloaded) Text("✓ ", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.primary)
        Text(fmtSec(t.duration), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        Box {
            IconButton(onClick = { menu = true }) { Icon(Icons.Filled.MoreVert, "More") }
            TrackMenu(vm, player, t, menu, { menu = false }, extraActions)
        }
    }
}

@Composable
fun TrackList(vm: MainViewModel, tracks: List<Track>, player: PlayerConnection, header: @Composable () -> Unit = {},
              extraActions: (Int) -> List<Pair<String, () -> Unit>> = { emptyList() }, onPlay: (Int) -> Unit) {
    val downloaded by (LocalContext.current.applicationContext as NttApp).downloads.ids.collectAsState()
    LazyColumn(Modifier.fillMaxSize()) {
        item { header() }
        if (tracks.isEmpty()) item { Text("Nothing here.", Modifier.padding(24.dp), color = MaterialTheme.colorScheme.onSurfaceVariant) }
        itemsIndexed(tracks, key = { i, t -> "${t.id}-$i" }) { i, t ->
            TrackRow(vm, player, t, t.mediaId == player.currentId, t.id in downloaded, extraActions(i)) { onPlay(i) }
        }
    }
}

@Composable
fun PlayAllRow(onPlay: () -> Unit, onShuffle: () -> Unit, onDownload: (() -> Unit)? = null, onQueue: (() -> Unit)? = null) {
    Row(Modifier.padding(horizontal = 16.dp, vertical = 4.dp), horizontalArrangement = Arrangement.spacedBy(8.dp),
        verticalAlignment = Alignment.CenterVertically) {
        Button(onClick = onPlay) { Icon(Icons.Filled.PlayArrow, null); Spacer(Modifier.width(4.dp)); Text("Play all") }
        OutlinedButton(onClick = onShuffle) { Icon(Icons.Filled.Shuffle, null); Spacer(Modifier.width(4.dp)); Text("Shuffle") }
        if (onQueue != null) IconButton(onClick = onQueue) { Icon(Icons.AutoMirrored.Filled.PlaylistAdd, "Add all to queue") }
        if (onDownload != null) IconButton(onClick = onDownload) { Icon(Icons.Filled.Download, "Download to this phone") }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun BackTitle(title: String, actions: @Composable () -> Unit = {}, onBack: () -> Unit) {
    TopAppBar(title = { Text(title, maxLines = 1, overflow = TextOverflow.Ellipsis) },
        navigationIcon = { IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back") } },
        actions = { actions() })
}

@Composable
private fun MusicPermission(vm: MainViewModel) {
    val context = LocalContext.current
    val perm = if (Build.VERSION.SDK_INT >= 33) Manifest.permission.READ_MEDIA_AUDIO else Manifest.permission.READ_EXTERNAL_STORAGE
    var granted by remember { mutableStateOf(ContextCompat.checkSelfPermission(context, perm) == PackageManager.PERMISSION_GRANTED) }
    val launcher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok -> granted = ok; if (ok) vm.refreshAll() }
    LaunchedEffect(Unit) { if (!granted) launcher.launch(perm) }
    if (!granted) Column(Modifier.padding(16.dp)) {
        Text("To play the music on this phone, NoTrackTunes needs access to your audio files. They are only read, and only uploaded to your server if you choose to.")
        Spacer(Modifier.height(8.dp))
        Button(onClick = { launcher.launch(perm) }) { Text("Allow access to music") }
    }
}

// ---------------------------------------------------------------- library: songs / artists / genres

private enum class Browse(val label: String) { Songs("Songs"), Artists("Artists"), Genres("Genres"), Folders("Folders") }

@Composable
fun LibraryTab(vm: MainViewModel, player: PlayerConnection) {
    var mode by rememberSaveable { mutableStateOf(Browse.Songs) }
    var openArtist by rememberSaveable { mutableStateOf<String?>(null) }
    var openGenre by rememberSaveable { mutableStateOf<String?>(null) }
    var openFolder by remember { mutableStateOf<Pair<app.notracktunes.data.Folder, Boolean>?>(null) }
    openFolder?.let { (f, onPhone) ->
        BackHandler { openFolder = null }
        LaunchedEffect(f.path, onPhone) { vm.openFolder(f, onPhone) }
        val list = vm.browseTracks
        TrackList(vm, list, player, header = {
            Column {
                BackTitle(f.name) { openFolder = null }
                Text((if (onPhone) "On this phone · " else "On the server · ") + f.path, Modifier.padding(horizontal = 16.dp),
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                if (list.isNotEmpty()) PlayAllRow({ vm.play(player, list, 0) }, { vm.shuffle(player, list) },
                    if (onPhone || vm.localOnly) null else ({ vm.download(list) }), { vm.addToQueue(player, list) })
            }
        }) { i -> vm.play(player, list, i) }
        return
    }
    val opened = openArtist ?: openGenre
    if (opened != null) {
        var onlyAlbum by remember(opened) { mutableStateOf<String?>(null) }
        BackHandler { if (onlyAlbum != null) onlyAlbum = null else { openArtist = null; openGenre = null } }
        LaunchedEffect(openArtist, openGenre) { openArtist?.let { vm.openArtist(it) } ?: openGenre?.let { vm.openGenre(it) } }
        val all = vm.browseTracks
        val list = remember(all, onlyAlbum) { onlyAlbum?.let { a -> all.filter { it.album == a } } ?: all }
        val artistAlbums = remember(all, openArtist) {
            if (openArtist == null) emptyList() else vm.albums.filter { a -> all.any { it.album == a.album } }.sortedBy { it.year ?: 0 }
        }
        TrackList(vm, list, player, header = {
            Column {
                BackTitle(opened) { openArtist = null; openGenre = null }
                if (artistAlbums.size > 1) LazyRow(contentPadding = PaddingValues(horizontal = 16.dp), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    items(artistAlbums, key = { it.album }) { a ->
                        Column(Modifier.width(110.dp).clickable { onlyAlbum = if (onlyAlbum == a.album) null else a.album }) {
                            Cover(a.localUri ?: vm.albumCoverUrl(a.album, a.artist), Modifier.size(110.dp))
                            Text((if (onlyAlbum == a.album) "✓ " else "") + a.album, maxLines = 1, overflow = TextOverflow.Ellipsis,
                                style = MaterialTheme.typography.bodySmall)
                        }
                    }
                }
                if (list.isNotEmpty()) PlayAllRow({ vm.play(player, list, 0) }, { vm.shuffle(player, list) },
                    if (vm.localOnly) null else ({ vm.download(list) }), { vm.addToQueue(player, list) })
                if (list.isNotEmpty()) TextButton(onClick = { vm.startRadio(player, artist = openArtist, genre = openGenre) },
                    Modifier.padding(horizontal = 8.dp)) { Text(if (openArtist != null) "📻 Artist radio" else "📻 Genre radio") }
            }
        }) { i -> vm.play(player, list, i) }
        return
    }
    val ctx = LocalContext.current
    var songSort by remember { mutableStateOf(SortPrefs.songs(ctx)) }
    var songDesc by remember { mutableStateOf(SortPrefs.desc(ctx, "songs")) }
    val songs = remember(vm.tracks, songSort, songDesc) { sortSongs(vm.tracks, songSort, songDesc) }
    val chips: @Composable () -> Unit = {
        Row(Modifier.padding(start = 16.dp, end = 4.dp), horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
            Row(Modifier.weight(1f).horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Browse.entries.filter { it != Browse.Genres || vm.genres.isNotEmpty() }.forEach { b ->
                    FilterChip(selected = mode == b, onClick = { mode = b }, label = { Text(b.label) })
                }
            }
            if (mode == Browse.Songs) SortButton(SongSort.entries.map { it to it.label }, songSort, songDesc,
                { songSort = it; SortPrefs.set(ctx, "songs", it.name) }, { songDesc = !songDesc; SortPrefs.setBool(ctx, "songs.desc", songDesc) })
        }
    }
    when (mode) {
        Browse.Songs -> TrackList(vm, songs, player, header = {
            Column {
                if (vm.localOnly) MusicPermission(vm)
                Spacer(Modifier.height(4.dp))
                chips()
                vm.stats?.let {
                    Text("${it.tracks} tracks · ${it.artists} artists · ${it.albums} albums",
                        Modifier.padding(horizontal = 16.dp), style = MaterialTheme.typography.bodySmall)
                }
                if (vm.loading) LinearProgressIndicator(Modifier.fillMaxWidth().padding(top = 4.dp))
                if (songs.isNotEmpty()) PlayAllRow({ vm.play(player, songs, 0) }, { vm.shuffle(player, songs) })
            }
        }) { i -> vm.play(player, songs, i) }
        Browse.Folders -> {
            LaunchedEffect(Unit) { vm.loadFolders() }
            var menuFor by remember { mutableStateOf<String?>(null) }
            LazyColumn(Modifier.fillMaxSize()) {
                item { Spacer(Modifier.height(12.dp)); chips(); MusicPermission(vm); Spacer(Modifier.height(4.dp)) }
                if (!vm.localOnly && vm.serverFolders.isNotEmpty()) {
                    item { Text("On the server", Modifier.padding(start = 16.dp, top = 12.dp, bottom = 4.dp), style = MaterialTheme.typography.titleSmall) }
                    items(vm.serverFolders, key = { "s" + it.path }) { f ->
                        FolderRow(f.name, "${f.root} · ${f.tracks} songs") { openFolder = f to false }
                    }
                }
                item {
                    Text("On this phone", Modifier.padding(start = 16.dp, top = 12.dp, bottom = 4.dp), style = MaterialTheme.typography.titleSmall)
                    Text("Every folder with music, on internal storage and SD card. Long-press a folder to hide it; hidden folders and more options: More → Music folders on this phone.",
                        Modifier.padding(horizontal = 16.dp), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
                if (vm.phoneFolders.isEmpty()) item { Text("No music found on this phone.", Modifier.padding(24.dp), color = MaterialTheme.colorScheme.onSurfaceVariant) }
                items(vm.phoneFolders, key = { "p" + it.path }) { f ->
                    Box {
                        FolderRow(f.name, "${f.root.removePrefix("/storage/emulated/0").ifEmpty { "/" }} · ${f.tracks} songs",
                            onLongClick = { menuFor = f.path }) { openFolder = f to true }
                        DropdownMenu(menuFor == f.path, { menuFor = null }) {
                            DropdownMenuItem({ Text("Hide this folder") }, { menuFor = null; vm.hideFolder(f.path) })
                        }
                    }
                }
            }
        }
        Browse.Artists, Browse.Genres -> {
            val names = if (mode == Browse.Artists) vm.artists else vm.genres
            LazyColumn(Modifier.fillMaxSize()) {
                item { Spacer(Modifier.height(12.dp)); chips(); Spacer(Modifier.height(4.dp)) }
                if (names.isEmpty()) item { Text("Nothing here.", Modifier.padding(24.dp), color = MaterialTheme.colorScheme.onSurfaceVariant) }
                items(names, key = { it }) { n ->
                    Text(n, Modifier.fillMaxWidth().clickable { if (mode == Browse.Artists) openArtist = n else openGenre = n }
                        .padding(horizontal = 16.dp, vertical = 14.dp), maxLines = 1, overflow = TextOverflow.Ellipsis)
                    HorizontalDivider()
                }
            }
        }
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun FolderRow(name: String, sub: String, onLongClick: (() -> Unit)? = null, onClick: () -> Unit) {
    Row(Modifier.fillMaxWidth().combinedClickable(onClick = onClick, onLongClick = onLongClick).padding(horizontal = 16.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically) {
        Text("📁", style = MaterialTheme.typography.titleMedium); Spacer(Modifier.width(14.dp))
        Column(Modifier.weight(1f)) {
            Text(name, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(sub, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
    }
    HorizontalDivider()
}

// ---------------------------------------------------------------- albums

@Composable
fun AlbumsTab(vm: MainViewModel, player: PlayerConnection) {
    var open by rememberSaveable { mutableStateOf<String?>(null) }
    val album = open
    if (album != null) {
        BackHandler { open = null }
        LaunchedEffect(album) { vm.openAlbum(album) }
        TrackList(vm, vm.albumTracks, player, header = {
            Column {
                BackTitle(album) { open = null }
                PlayAllRow({ vm.play(player, vm.albumTracks, 0) }, { vm.shuffle(player, vm.albumTracks) },
                    if (vm.localOnly) null else ({ vm.download(vm.albumTracks) }), { vm.addToQueue(player, vm.albumTracks) })
            }
        }) { i -> vm.play(player, vm.albumTracks, i) }
        return
    }
    val ctx = LocalContext.current
    var sort by remember { mutableStateOf(SortPrefs.albums(ctx)) }
    var desc by remember { mutableStateOf(SortPrefs.desc(ctx, "albums")) }
    var grid by remember { mutableStateOf(SortPrefs.albumGrid(ctx)) }
    val albums = remember(vm.albums, sort, desc) { sortAlbums(vm.albums, sort, desc) }
    val cover = { a: Album -> a.localUri ?: vm.albumCoverUrl(a.album, a.artist) }
    val header: @Composable () -> Unit = {
        Row(Modifier.fillMaxWidth().padding(start = 16.dp, top = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            Text("${albums.size} albums", Modifier.weight(1f), style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant)
            SortButton(AlbumSort.entries.map { it to it.label }, sort, desc,
                { sort = it; SortPrefs.set(ctx, "albums", it.name) }, { desc = !desc; SortPrefs.setBool(ctx, "albums.desc", desc) },
                listOf((if (grid) "Show as list" else "Show as grid") to { grid = !grid; SortPrefs.setBool(ctx, "album_grid", grid) }))
        }
    }
    if (grid) { AlbumGrid(albums, cover, header) { open = it.album }; return }
    LazyColumn(Modifier.fillMaxSize()) {
        item { header() }
        items(albums, key = { "${it.album}-${it.artist}" }) { a ->
            Row(Modifier.fillMaxWidth().clickable { open = a.album }.padding(horizontal = 16.dp, vertical = 8.dp),
                verticalAlignment = Alignment.CenterVertically) {
                Cover(cover(a), Modifier.size(56.dp))
                Spacer(Modifier.width(12.dp))
                Column {
                    Text(a.album, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    Text(listOfNotNull(a.artist, a.year?.toString()?.take(4), "${a.tracks} tracks").joinToString(" · "),
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
            }
            HorizontalDivider()
        }
    }
}

// ---------------------------------------------------------------- playlists

@Composable
fun NameDialog(title: String, initial: String = "", confirm: String = "Save", onDismiss: () -> Unit, onDone: (String) -> Unit) {
    var name by remember { mutableStateOf(initial) }
    AlertDialog(onDismissRequest = onDismiss, title = { Text(title) },
        text = { OutlinedTextField(name, { name = it.take(200) }, singleLine = true, label = { Text("Name") }) },
        confirmButton = { TextButton(enabled = name.isNotBlank(), onClick = { onDismiss(); onDone(name.trim()) }) { Text(confirm) } },
        dismissButton = { TextButton(onClick = onDismiss) { Text("Cancel") } })
}

@Composable
fun AddToPlaylistDialog(vm: MainViewModel, tracks: List<Track>, onDismiss: () -> Unit) {
    var creating by remember { mutableStateOf(false) }
    if (creating) { NameDialog("New playlist", confirm = "Create", onDismiss = onDismiss) { vm.createPlaylist(it, tracks) }; return }
    AlertDialog(onDismissRequest = onDismiss, title = { Text("Add to playlist") },
        text = {
            LazyColumn {
                item {
                    Row(Modifier.fillMaxWidth().clickable { creating = true }.padding(vertical = 12.dp), verticalAlignment = Alignment.CenterVertically) {
                        Icon(Icons.Filled.Add, null); Spacer(Modifier.width(8.dp)); Text("New playlist…")
                    }
                }
                items(vm.playlists, key = { it.id }) { p ->
                    Text(p.name, Modifier.fillMaxWidth().clickable { onDismiss(); vm.addToPlaylist(p.id, tracks) }.padding(vertical = 12.dp))
                }
            }
        },
        confirmButton = { TextButton(onClick = onDismiss) { Text("Cancel") } })
}

@Composable
fun PlaylistsTab(vm: MainViewModel, player: PlayerConnection) {
    var open by rememberSaveable { mutableStateOf<Int?>(null) }
    var openSmart by rememberSaveable { mutableStateOf<Int?>(null) }
    var creating by remember { mutableStateOf(false) }
    if (creating) NameDialog("New playlist", confirm = "Create", onDismiss = { creating = false }) { vm.createPlaylist(it) }
    val id = open
    if (id != null) { PlaylistDetailScreen(vm, player, id) { open = null }; return }
    val sid = openSmart
    if (sid != null) { SmartDetailScreen(vm, player, sid) { openSmart = null }; return }
    LazyColumn(Modifier.fillMaxSize()) {
        if (!vm.localOnly) item {
            Row(Modifier.fillMaxWidth().clickable { creating = true }.padding(16.dp), verticalAlignment = Alignment.CenterVertically) {
                Icon(Icons.Filled.Add, null, tint = MaterialTheme.colorScheme.primary); Spacer(Modifier.width(12.dp))
                Text("New playlist", color = MaterialTheme.colorScheme.primary)
            }
            Row(Modifier.fillMaxWidth().clickable { vm.tool = Tool.Import }.padding(16.dp), verticalAlignment = Alignment.CenterVertically) {
                Text("⤓", color = MaterialTheme.colorScheme.primary); Spacer(Modifier.width(16.dp))
                Text("Import playlist (Spotify CSV, M3U, YouTube…)", color = MaterialTheme.colorScheme.primary)
            }
            Row(Modifier.fillMaxWidth().clickable { vm.tool = Tool.SmartEdit(null) }.padding(16.dp), verticalAlignment = Alignment.CenterVertically) {
                Text("✨", color = MaterialTheme.colorScheme.primary); Spacer(Modifier.width(16.dp))
                Text("New smart playlist", color = MaterialTheme.colorScheme.primary)
            }
            HorizontalDivider()
            Column(Modifier.fillMaxWidth().clickable { vm.tool = Tool.Favourites }.padding(horizontal = 16.dp, vertical = 12.dp)) {
                Text("❤ Favourites"); Text("Songs you marked with ❤", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            HorizontalDivider()
            Column(Modifier.fillMaxWidth().clickable { vm.tool = Tool.Continue }.padding(horizontal = 16.dp, vertical = 12.dp)) {
                Text("⏯ Continue listening"); Text("Audiobooks and long mixes you started", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            HorizontalDivider()
            if (vm.serverFeatures["podcasts"] == true) {
                Column(Modifier.fillMaxWidth().clickable { vm.tool = Tool.Podcasts }.padding(horizontal = 16.dp, vertical = 12.dp)) {
                    Text("🎙 Podcasts"); Text("Your subscriptions, downloaded on the server", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
                HorizontalDivider()
            }
        }
        if (vm.playlists.isEmpty()) item {
            Text(if (vm.localOnly) "Playlists live on your NoTrackTunes server. Connect one in the More tab."
                 else "No playlists yet. Long-press a song (or tap ⋮) → “Add to playlist”.", Modifier.padding(24.dp),
                color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        items(vm.playlists, key = { it.id }) { p ->
            Column(Modifier.fillMaxWidth().clickable { open = p.id }.padding(horizontal = 16.dp, vertical = 12.dp)) {
                Text(p.name); Text("${p.tracks} tracks", style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            HorizontalDivider()
        }
        if (vm.smartLists.isNotEmpty()) item {
            Text("Smart playlists", Modifier.padding(start = 16.dp, top = 20.dp, bottom = 4.dp), style = MaterialTheme.typography.titleSmall)
        }
        items(vm.smartLists, key = { "s" + it.id }) { p ->
            Column(Modifier.fillMaxWidth().clickable { openSmart = p.id }.padding(horizontal = 16.dp, vertical = 12.dp)) {
                Text("✨ ${p.name}"); Text("Updates itself from its rules", style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            HorizontalDivider()
        }
    }
}

@Composable
private fun SmartDetailScreen(vm: MainViewModel, player: PlayerConnection, id: Int, onBack: () -> Unit) {
    BackHandler { onBack() }
    LaunchedEffect(id) { vm.openSmart(id) }
    val d = vm.smartDetail?.takeIf { it.id == id }
    val tracks = d?.tracks ?: emptyList()
    Column(Modifier.fillMaxSize()) {
        BackTitle("✨ " + (d?.name ?: vm.smartLists.firstOrNull { it.id == id }?.name ?: ""), actions = {
            if (!vm.localOnly) TextButton(onClick = { vm.tool = Tool.SmartEdit(id) }) { Text("Edit") }
        }, onBack = onBack)
        // deleted in the editor -> leave
        LaunchedEffect(vm.smartLists) { if (vm.smartLists.none { it.id == id }) onBack() }
        TrackList(vm, tracks, player, header = {
            if (tracks.isNotEmpty()) PlayAllRow(onPlay = { vm.play(player, tracks, 0) }, onShuffle = { vm.play(player, tracks.shuffled(), 0) },
                onDownload = { vm.download(tracks) }, onQueue = { vm.addToQueue(player, tracks) })
            else if (d != null) Text("No songs match these rules right now.", Modifier.padding(24.dp), color = MaterialTheme.colorScheme.onSurfaceVariant)
        }) { i -> vm.play(player, tracks, i) }
    }
}

@Composable
private fun PlaylistDetailScreen(vm: MainViewModel, player: PlayerConnection, id: Int, onBack: () -> Unit) {
    var editing by remember { mutableStateOf(false) }
    var renaming by remember { mutableStateOf(false) }
    var deleting by remember { mutableStateOf(false) }
    var menu by remember { mutableStateOf(false) }
    val edited = remember { mutableStateListOf<Track>() }
    BackHandler { if (editing) editing = false else onBack() }
    LaunchedEffect(id) { vm.openPlaylist(id) }
    val d = vm.detail?.takeIf { it.id == id }
    val tracks = d?.tracks ?: emptyList()
    if (renaming) NameDialog("Rename playlist", d?.name ?: "", onDismiss = { renaming = false }) { vm.renamePlaylist(id, it) }
    if (deleting) AlertDialog(onDismissRequest = { deleting = false }, title = { Text("Delete “${d?.name}”?") },
        text = { Text("Your music files are not affected.") },
        confirmButton = { TextButton(onClick = { deleting = false; vm.deletePlaylist(id); onBack() }) { Text("Delete") } },
        dismissButton = { TextButton(onClick = { deleting = false }) { Text("Cancel") } })

    val actions: @Composable () -> Unit = {
        if (editing) TextButton(onClick = { vm.savePlaylist(id, edited.toList()); editing = false }) { Text("Done") }
        else if (!vm.localOnly) Box {
            IconButton(onClick = { menu = true }) { Icon(Icons.Filled.MoreVert, "Playlist options") }
            DropdownMenu(menu, { menu = false }) {
                DropdownMenuItem({ Text("Edit order / remove songs") }, { menu = false; edited.clear(); edited.addAll(tracks); editing = true },
                    leadingIcon = { Icon(Icons.Filled.Edit, null) })
                DropdownMenuItem({ Text("Rename") }, { menu = false; renaming = true })
                DropdownMenuItem({ Text("Delete playlist") }, { menu = false; deleting = true })
            }
        }
    }
    if (editing) {
        LazyColumn(Modifier.fillMaxSize()) {
            item { BackTitle("Editing: ${d?.name ?: ""}", actions) { editing = false } }
            itemsIndexed(edited, key = { i, t -> "${t.id}-$i" }) { i, t ->
                EditRow(t.title ?: "?", t.artist, up = { if (i > 0) edited.add(i - 1, edited.removeAt(i)) },
                    down = { if (i < edited.lastIndex) edited.add(i + 1, edited.removeAt(i)) }, remove = { edited.removeAt(i) })
            }
        }
        return
    }
    TrackList(vm, tracks, player, header = {
        Column {
            BackTitle(d?.name ?: "Playlist", actions, onBack)
            if (!vm.localOnly) {
                val pinned by vm.downloads.pinned.collectAsState()
                Row(Modifier.fillMaxWidth().clickable { vm.downloads.setPinned(id, id !in pinned) }.padding(horizontal = 16.dp),
                    verticalAlignment = Alignment.CenterVertically) {
                    Text("Keep downloaded on this phone", Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium)
                    Switch(checked = id in pinned, onCheckedChange = { vm.downloads.setPinned(id, it) })
                }
            }
            if (tracks.isNotEmpty()) PlayAllRow({ vm.play(player, tracks, 0) }, { vm.shuffle(player, tracks) },
                if (vm.localOnly) null else ({ vm.download(tracks) }), { vm.addToQueue(player, tracks) })
        }
    }, extraActions = { i -> listOf("Remove from this playlist" to { vm.savePlaylist(id, tracks.filterIndexed { j, _ -> j != i }) }) }) { i ->
        vm.play(player, tracks, i)
    }
}

@Composable
private fun EditRow(title: String, sub: String?, up: () -> Unit, down: () -> Unit, remove: () -> Unit, highlight: Boolean = false) {
    Row(Modifier.fillMaxWidth().padding(start = 16.dp), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(title, maxLines = 1, overflow = TextOverflow.Ellipsis,
                color = if (highlight) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurface)
            Text(sub ?: "", maxLines = 1, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        IconButton(onClick = up) { Icon(Icons.Filled.KeyboardArrowUp, "Move up") }
        IconButton(onClick = down) { Icon(Icons.Filled.KeyboardArrowDown, "Move down") }
        IconButton(onClick = remove) { Icon(Icons.Filled.Close, "Remove") }
    }
}

// ---------------------------------------------------------------- queue

@Composable
fun QueueTab(vm: MainViewModel, player: PlayerConnection) {
    val c = player.controller
    var editing by remember { mutableStateOf(false) }
    var version by remember { mutableStateOf(0) }
    val items = remember(player.count, player.currentId, player.index, version) {
        (0 until (c?.mediaItemCount ?: 0)).map { c!!.getMediaItemAt(it) }
    }
    LazyColumn(Modifier.fillMaxSize()) {
        item {
            Row(Modifier.fillMaxWidth().padding(start = 16.dp, end = 8.dp, top = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                Text("Queue", Modifier.weight(1f), style = MaterialTheme.typography.titleMedium)
                if (items.isNotEmpty()) {
                    TextButton(onClick = { editing = !editing }) { Text(if (editing) "Done" else "Edit") }
                    if (editing) TextButton(onClick = { vm.clearQueue(player); editing = false }) { Text("Clear") }
                }
            }
        }
        if (items.isEmpty()) item { Text("The queue is empty. Use ⋮ → “Add to queue” on any song.", Modifier.padding(horizontal = 16.dp),
            color = MaterialTheme.colorScheme.onSurfaceVariant) }
        itemsIndexed(items) { i, m ->
            val current = i == player.index
            val title = m.mediaMetadata.title?.toString() ?: "?"
            val artist = m.mediaMetadata.artist?.toString()
            if (editing) EditRow(title, artist, highlight = current,
                up = { vm.moveInQueue(player, i, i - 1); version++ }, down = { vm.moveInQueue(player, i, i + 1); version++ },
                remove = { vm.removeFromQueue(player, i); version++ })
            else Column(Modifier.fillMaxWidth().clickable { c?.seekTo(i, 0); c?.play() }.padding(horizontal = 16.dp, vertical = 10.dp)) {
                Text(title, color = if (current) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurface,
                    fontWeight = if (current) FontWeight.SemiBold else FontWeight.Normal)
                Text(artist ?: "", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
    }
}

// ---------------------------------------------------------------- search (one box for everything)

@Composable
fun GlobalSearchBar(vm: MainViewModel) {
    OutlinedTextField(vm.searchText, { vm.globalSearch(it) }, leadingIcon = { Icon(Icons.Filled.Search, null) },
        trailingIcon = { if (vm.searchText.isNotEmpty()) IconButton(onClick = { vm.globalSearch("") }) { Icon(Icons.Filled.Close, "Clear") } },
        placeholder = { Text("Songs, artists, albums, genres, playlists…") }, singleLine = true,
        modifier = Modifier.fillMaxWidth().padding(16.dp, 10.dp, 16.dp, 6.dp))
}

private sealed interface Opened {
    data class Artist(val name: String) : Opened
    data class Genre(val name: String) : Opened
    data class AlbumOf(val album: String) : Opened
    data class Pl(val id: Int) : Opened
    data class Smart(val id: Int) : Opened
}

@Composable
fun SearchScreen(vm: MainViewModel, player: PlayerConnection) {
    var opened by remember(vm.searchText) { mutableStateOf<Opened?>(null) }
    val o = opened
    if (o != null) {
        BackHandler { opened = null }
        LaunchedEffect(o) {
            when (o) {
                is Opened.Artist -> vm.openArtist(o.name)
                is Opened.Genre -> vm.openGenre(o.name)
                is Opened.AlbumOf -> vm.openAlbum(o.album)
                is Opened.Pl -> vm.openPlaylist(o.id)
                is Opened.Smart -> vm.openSmart(o.id)
            }
        }
        val (title, list) = when (o) {
            is Opened.Artist -> o.name to vm.browseTracks
            is Opened.Genre -> o.name to vm.browseTracks
            is Opened.AlbumOf -> o.album to vm.albumTracks
            is Opened.Pl -> (vm.detail?.name ?: "") to (vm.detail?.takeIf { it.id == o.id }?.tracks ?: emptyList())
            is Opened.Smart -> ("✨ " + (vm.smartDetail?.name ?: "")) to (vm.smartDetail?.takeIf { it.id == o.id }?.tracks ?: emptyList())
        }
        TrackList(vm, list, player, header = {
            Column {
                BackTitle(title) { opened = null }
                if (list.isNotEmpty()) PlayAllRow({ vm.play(player, list, 0) }, { vm.shuffle(player, list) },
                    if (vm.localOnly) null else ({ vm.download(list) }), { vm.addToQueue(player, list) })
            }
        }) { i -> vm.play(player, list, i) }
        return
    }
    val r = vm.searchResult
    if (r == null) { Box(Modifier.fillMaxSize().padding(24.dp)) { LinearProgressIndicator(Modifier.fillMaxWidth()) }; return }
    val empty = r.artists.isEmpty() && r.albums.isEmpty() && r.genres.isEmpty() && r.playlists.isEmpty() && r.smart.isEmpty() && r.tracks.isEmpty()
    if (empty) { Text("Nothing found.", Modifier.padding(24.dp), color = MaterialTheme.colorScheme.onSurfaceVariant); return }
    TrackList(vm, r.tracks, player, header = {
        Column {
            @Composable fun head(t: String) = Text(t.uppercase(), Modifier.padding(start = 16.dp, top = 14.dp, bottom = 4.dp),
                style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
            @Composable fun row(title: String, sub: String, onClick: () -> Unit, cover: (@Composable () -> Unit)? = null) =
                Row(Modifier.fillMaxWidth().clickable(onClick = onClick).padding(horizontal = 16.dp, vertical = 8.dp),
                    verticalAlignment = Alignment.CenterVertically) {
                    cover?.let { it(); Spacer(Modifier.width(12.dp)) }
                    Column(Modifier.weight(1f)) {
                        Text(title, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        Text(sub, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1)
                    }
                }
            if (r.artists.isNotEmpty()) { head("Artists"); r.artists.forEach { a -> row(a.name, "Artist · ${a.tracks} songs", { opened = Opened.Artist(a.name) }) } }
            if (r.albums.isNotEmpty()) { head("Albums"); r.albums.forEach { a ->
                row(a.album, listOfNotNull("Album", a.artist, a.year?.toString()).joinToString(" · "), { opened = Opened.AlbumOf(a.album) }) {
                    Cover(vm.albumCoverUrl(a.album, a.artist), Modifier.size(44.dp))
                } } }
            if (r.genres.isNotEmpty()) { head("Genres"); r.genres.forEach { g -> row(g.name, "Genre · ${g.tracks} songs", { opened = Opened.Genre(g.name) }) } }
            if (r.playlists.isNotEmpty() || r.smart.isNotEmpty()) {
                head("Playlists")
                r.playlists.forEach { p -> row(p.name, "Playlist · ${p.tracks} songs", { opened = Opened.Pl(p.id) }) }
                r.smart.forEach { p -> row("✨ " + p.name, "Smart playlist", { opened = Opened.Smart(p.id) }) }
            }
            if (r.tracks.isNotEmpty()) head(if (r.trackCount > r.tracks.size) "Songs (top ${r.tracks.size} of ${r.trackCount})" else "Songs")
        }
    }) { i -> vm.play(player, r.tracks, i) }
}
