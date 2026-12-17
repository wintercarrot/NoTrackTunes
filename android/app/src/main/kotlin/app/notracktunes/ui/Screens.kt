package app.notracktunes.ui

import android.annotation.SuppressLint
import android.content.Intent
import android.net.Uri
import android.webkit.CookieManager
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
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
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.QueueMusic
import androidx.compose.material.icons.filled.Album
import androidx.compose.material.icons.filled.LibraryMusic
import androidx.compose.material.icons.filled.MoreHoriz
import androidx.compose.material.icons.filled.Pause
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.PlaylistPlay
import androidx.compose.material.icons.filled.Search
import androidx.compose.material.icons.filled.Shuffle
import androidx.compose.material.icons.filled.SkipNext
import androidx.compose.material.icons.filled.SkipPrevious
import androidx.compose.material.icons.filled.KeyboardArrowDown
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material3.Button
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilledIconButton
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Slider
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import app.notracktunes.data.ServerSettings
import app.notracktunes.data.Track
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec

fun fmt(ms: Long): String { val s = ms / 1000; return "%d:%02d".format(s / 60, s % 60) }
fun fmtSec(sec: Double?): String = sec?.let { fmt((it * 1000).toLong()) } ?: ""

// ---------------------------------------------------------------- connect

@Composable
fun ConnectScreen(vm: MainViewModel) {
    var url by rememberSaveable { mutableStateOf("") }
    var token by rememberSaveable { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var err by remember { mutableStateOf<String?>(null) }
    val scope = rememberCoroutineScope()
    Column(Modifier.fillMaxSize().padding(24.dp), verticalArrangement = Arrangement.Center) {
        Text("NoTrackTunes", style = MaterialTheme.typography.headlineMedium, color = MaterialTheme.colorScheme.primary)
        Spacer(Modifier.height(8.dp))
        Text("Connect to your NoTrackTunes server (laptop, NAS, or this phone).", style = MaterialTheme.typography.bodyMedium)
        Spacer(Modifier.height(20.dp))
        OutlinedTextField(url, { url = it }, label = { Text("Server address") },
            placeholder = { Text("laptop.your-tailnet.ts.net:8411") }, singleLine = true,
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri), modifier = Modifier.fillMaxWidth())
        Spacer(Modifier.height(8.dp))
        OutlinedTextField(token, { token = it }, label = { Text("Access token (if the server has one)") }, singleLine = true,
            visualTransformation = PasswordVisualTransformation(), modifier = Modifier.fillMaxWidth())
        Spacer(Modifier.height(16.dp))
        Button(onClick = {
            busy = true; err = null
            scope.launch { err = vm.connect(url, token); busy = false }
        }, enabled = !busy && url.isNotBlank(), modifier = Modifier.fillMaxWidth()) { Text(if (busy) "Connecting…" else "Connect") }
        err?.let { Spacer(Modifier.height(12.dp)); Text(it, color = MaterialTheme.colorScheme.error) }
        Spacer(Modifier.height(20.dp))
        Text("🔒 The token is stored encrypted on this phone and only ever sent to this server. " +
            "Connections must use https:// (plain http only to this phone itself).",
            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

// ---------------------------------------------------------------- main shell

private enum class Tab(val label: String, val icon: ImageVector) {
    Library("Library", Icons.Filled.LibraryMusic), Albums("Albums", Icons.Filled.Album),
    Playlists("Playlists", Icons.Filled.PlaylistPlay), Queue("Queue", Icons.AutoMirrored.Filled.QueueMusic),
    More("More", Icons.Filled.MoreHoriz),
}

@Composable
fun MainScreen(vm: MainViewModel, player: PlayerConnection, settings: ServerSettings) {
    var tab by rememberSaveable { mutableStateOf(Tab.Library) }
    var fullPlayer by rememberSaveable { mutableStateOf(false) }
    LaunchedEffect(settings.baseUrl) { vm.refreshAll() }
    LaunchedEffect(player.controller) { if (player.controller != null) vm.restoreQueue(player) }
    LaunchedEffect(player.isPlaying) { while (player.isPlaying) { player.refresh(); delay(500) } }

    if (fullPlayer) {
        BackHandler { fullPlayer = false }
        PlayerScreen(player) { fullPlayer = false }
        return
    }
    Scaffold(bottomBar = {
        Column {
            MiniPlayer(player) { fullPlayer = true }
            NavigationBar {
                Tab.entries.forEach { t ->
                    NavigationBarItem(selected = tab == t, onClick = { tab = t },
                        icon = { Icon(t.icon, null) }, label = { Text(t.label) })
                }
            }
        }
    }) { pad ->
        Box(Modifier.padding(pad).fillMaxSize()) {
            when (tab) {
                Tab.Library -> LibraryTab(vm, player)
                Tab.Albums -> AlbumsTab(vm, player)
                Tab.Playlists -> PlaylistsTab(vm, player)
                Tab.Queue -> QueueTab(player)
                Tab.More -> MoreTab(vm, settings)
            }
            vm.error?.let { ErrorBanner(it) { vm.error = null } }
            player.error?.let { ErrorBanner(it) {} }
        }
    }
}

@Composable
private fun ErrorBanner(msg: String, onDismiss: () -> Unit) {
    Surface(color = MaterialTheme.colorScheme.errorContainer, modifier = Modifier.fillMaxWidth().clickable { onDismiss() }) {
        Text(msg, Modifier.padding(12.dp), color = MaterialTheme.colorScheme.onErrorContainer)
    }
}

// ---------------------------------------------------------------- lists

@Composable
fun TrackRow(t: Track, playing: Boolean, onClick: () -> Unit) {
    Row(Modifier.fillMaxWidth().clickable(onClick = onClick).padding(horizontal = 16.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(t.title ?: "Unknown", maxLines = 1, overflow = TextOverflow.Ellipsis,
                color = if (playing) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurface,
                fontWeight = if (playing) FontWeight.SemiBold else FontWeight.Normal)
            Text(listOfNotNull(t.artist, t.album).joinToString(" — "), maxLines = 1, overflow = TextOverflow.Ellipsis,
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        Text(fmtSec(t.duration), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

@Composable
private fun TrackList(tracks: List<Track>, player: PlayerConnection, header: @Composable () -> Unit = {}, onPlay: (Int) -> Unit) {
    LazyColumn(Modifier.fillMaxSize()) {
        item { header() }
        if (tracks.isEmpty()) item { Text("Nothing here.", Modifier.padding(24.dp), color = MaterialTheme.colorScheme.onSurfaceVariant) }
        itemsIndexed(tracks, key = { i, t -> "${t.id}-$i" }) { i, t -> TrackRow(t, t.id == player.currentId) { onPlay(i) } }
    }
}

@Composable
private fun PlayAllRow(onPlay: () -> Unit, onShuffle: () -> Unit) {
    Row(Modifier.padding(horizontal = 16.dp, vertical = 4.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Button(onClick = onPlay) { Icon(Icons.Filled.PlayArrow, null); Spacer(Modifier.width(4.dp)); Text("Play all") }
        OutlinedButton(onClick = onShuffle) { Icon(Icons.Filled.Shuffle, null); Spacer(Modifier.width(4.dp)); Text("Shuffle") }
    }
}

@Composable
fun LibraryTab(vm: MainViewModel, player: PlayerConnection) {
    TrackList(vm.tracks, player, header = {
        Column {
            OutlinedTextField(vm.query, { vm.search(it) }, leadingIcon = { Icon(Icons.Filled.Search, null) },
                placeholder = { Text("Search title, artist, album…") }, singleLine = true,
                modifier = Modifier.fillMaxWidth().padding(16.dp, 12.dp, 16.dp, 4.dp))
            vm.stats?.let {
                Text("${it.tracks} tracks · ${it.artists} artists · ${it.albums} albums",
                    Modifier.padding(horizontal = 16.dp), style = MaterialTheme.typography.bodySmall)
            }
            if (vm.loading) LinearProgressIndicator(Modifier.fillMaxWidth().padding(top = 4.dp))
            if (vm.tracks.isNotEmpty()) PlayAllRow({ vm.play(player, vm.tracks, 0) }, { vm.shuffle(player, vm.tracks) })
        }
    }) { i -> vm.play(player, vm.tracks, i) }
}

@Composable
fun AlbumsTab(vm: MainViewModel, player: PlayerConnection) {
    var open by rememberSaveable { mutableStateOf<String?>(null) }
    val album = open
    if (album != null) {
        BackHandler { open = null }
        LaunchedEffect(album) { vm.openAlbum(album) }
        TrackList(vm.albumTracks, player, header = {
            Column {
                BackTitle(album) { open = null }
                PlayAllRow({ vm.play(player, vm.albumTracks, 0) }, { vm.shuffle(player, vm.albumTracks) })
            }
        }) { i -> vm.play(player, vm.albumTracks, i) }
        return
    }
    LazyColumn(Modifier.fillMaxSize()) {
        items(vm.albums, key = { "${it.album}-${it.artist}" }) { a ->
            Column(Modifier.fillMaxWidth().clickable { open = a.album }.padding(horizontal = 16.dp, vertical = 12.dp)) {
                Text(a.album, maxLines = 1, overflow = TextOverflow.Ellipsis)
                Text(listOfNotNull(a.artist, a.year?.toString(), "${a.tracks} tracks").joinToString(" · "),
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            HorizontalDivider()
        }
    }
}

@Composable
fun PlaylistsTab(vm: MainViewModel, player: PlayerConnection) {
    var open by rememberSaveable { mutableStateOf<Int?>(null) }
    val id = open
    if (id != null) {
        BackHandler { open = null }
        LaunchedEffect(id) { vm.openPlaylist(id) }
        val d = vm.detail?.takeIf { it.id == id }
        val tracks = d?.tracks ?: emptyList()
        TrackList(tracks, player, header = {
            Column {
                BackTitle(d?.name ?: "Playlist") { open = null }
                if (tracks.isNotEmpty()) PlayAllRow({ vm.play(player, tracks, 0) }, { vm.shuffle(player, tracks) })
            }
        }) { i -> vm.play(player, tracks, i) }
        return
    }
    LazyColumn(Modifier.fillMaxSize()) {
        if (vm.playlists.isEmpty()) item {
            Text("No playlists yet. Create them in the More tab (web UI).", Modifier.padding(24.dp),
                color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        items(vm.playlists, key = { it.id }) { p ->
            Column(Modifier.fillMaxWidth().clickable { open = p.id }.padding(horizontal = 16.dp, vertical = 12.dp)) {
                Text(p.name); Text("${p.tracks} tracks", style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            HorizontalDivider()
        }
    }
}

@Composable
fun QueueTab(player: PlayerConnection) {
    val c = player.controller
    val items = remember(player.count, player.currentId) {
        (0 until (c?.mediaItemCount ?: 0)).map { c!!.getMediaItemAt(it) }
    }
    LazyColumn(Modifier.fillMaxSize()) {
        item { Text("Up next", Modifier.padding(16.dp), style = MaterialTheme.typography.titleMedium) }
        if (items.isEmpty()) item { Text("The queue is empty.", Modifier.padding(horizontal = 16.dp), color = MaterialTheme.colorScheme.onSurfaceVariant) }
        itemsIndexed(items) { i, m ->
            val current = i == player.index
            Column(Modifier.fillMaxWidth().clickable { c?.seekTo(i, 0); c?.play() }.padding(horizontal = 16.dp, vertical = 10.dp)) {
                Text(m.mediaMetadata.title?.toString() ?: "?", color = if (current) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurface)
                Text(m.mediaMetadata.artist?.toString() ?: "", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun BackTitle(title: String, onBack: () -> Unit) {
    TopAppBar(title = { Text(title, maxLines = 1, overflow = TextOverflow.Ellipsis) },
        navigationIcon = { IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back") } })
}

// ---------------------------------------------------------------- player

@Composable
fun MiniPlayer(player: PlayerConnection, onOpen: () -> Unit) {
    if (player.count == 0) return
    Surface(tonalElevation = 3.dp) {
        Column {
            if (player.duration > 0) LinearProgressIndicator(
                progress = { (player.position.toFloat() / player.duration).coerceIn(0f, 1f) }, Modifier.fillMaxWidth().height(2.dp))
            Row(Modifier.fillMaxWidth().clickable(onClick = onOpen).padding(horizontal = 12.dp, vertical = 8.dp),
                verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(player.title ?: "", maxLines = 1, overflow = TextOverflow.Ellipsis, fontWeight = FontWeight.SemiBold)
                    Text(player.artist ?: "", maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.bodySmall)
                }
                IconButton(onClick = { player.controller?.let { if (it.isPlaying) it.pause() else it.play() } }) {
                    Icon(if (player.isPlaying) Icons.Filled.Pause else Icons.Filled.PlayArrow, "Play/pause")
                }
                IconButton(onClick = { player.controller?.seekToNextMediaItem() }) { Icon(Icons.Filled.SkipNext, "Next") }
            }
        }
    }
}

@Composable
fun PlayerScreen(player: PlayerConnection, onClose: () -> Unit) {
    var dragging by remember { mutableStateOf(false) }
    var dragValue by remember { mutableFloatStateOf(0f) }
    val c = player.controller
    Column(Modifier.fillMaxSize().background(MaterialTheme.colorScheme.background).padding(24.dp),
        horizontalAlignment = Alignment.CenterHorizontally) {
        Row(Modifier.fillMaxWidth()) { IconButton(onClick = onClose) { Icon(Icons.Filled.KeyboardArrowDown, "Close") } }
        Spacer(Modifier.weight(1f))
        Box(Modifier.size(240.dp).background(MaterialTheme.colorScheme.primary.copy(alpha = 0.15f), MaterialTheme.shapes.extraLarge),
            contentAlignment = Alignment.Center) { Icon(Icons.Filled.Album, null, Modifier.size(120.dp), tint = MaterialTheme.colorScheme.primary) }
        Spacer(Modifier.height(32.dp))
        Text(player.title ?: "Nothing playing", style = MaterialTheme.typography.headlineSmall, maxLines = 2, overflow = TextOverflow.Ellipsis)
        Text(listOfNotNull(player.artist, player.album).joinToString(" — "), color = MaterialTheme.colorScheme.onSurfaceVariant,
            maxLines = 1, overflow = TextOverflow.Ellipsis)
        Spacer(Modifier.height(24.dp))
        val frac = if (player.duration > 0) player.position.toFloat() / player.duration else 0f
        Slider(value = if (dragging) dragValue else frac.coerceIn(0f, 1f),
            onValueChange = { dragging = true; dragValue = it },
            onValueChangeFinished = { c?.seekTo((dragValue * player.duration).toLong()); dragging = false; player.refresh() })
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
            Text(fmt(if (dragging) (dragValue * player.duration).toLong() else player.position), style = MaterialTheme.typography.bodySmall)
            Text(fmt(player.duration), style = MaterialTheme.typography.bodySmall)
        }
        Spacer(Modifier.height(16.dp))
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(24.dp)) {
            IconButton(onClick = { c?.seekToPrevious() }) { Icon(Icons.Filled.SkipPrevious, "Previous", Modifier.size(36.dp)) }
            FilledIconButton(onClick = { c?.let { if (it.isPlaying) it.pause() else it.play() } }, Modifier.size(72.dp)) {
                Icon(if (player.isPlaying) Icons.Filled.Pause else Icons.Filled.PlayArrow, "Play/pause", Modifier.size(40.dp))
            }
            IconButton(onClick = { c?.seekToNextMediaItem() }) { Icon(Icons.Filled.SkipNext, "Next", Modifier.size(36.dp)) }
        }
        Spacer(Modifier.weight(1.5f))
    }
}

// ---------------------------------------------------------------- more (web UI)

/** Same derivation as the server's session cookie (HMAC-SHA256(token, "ntt-session-v1")),
 *  so the web view is signed in without ever putting the raw token in a cookie. */
private fun sessionValue(token: String): String {
    val mac = Mac.getInstance("HmacSHA256").apply { init(SecretKeySpec(token.toByteArray(), "HmacSHA256")) }
    return mac.doFinal("ntt-session-v1".toByteArray()).joinToString("") { "%02x".format(it) }
}

@SuppressLint("SetJavaScriptEnabled")
@Composable
fun MoreTab(vm: MainViewModel, settings: ServerSettings) {
    val context = LocalContext.current
    var showWeb by rememberSaveable { mutableStateOf(false) }
    if (!showWeb) {
        Column(Modifier.fillMaxSize().padding(24.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            Text("Connected to", style = MaterialTheme.typography.labelMedium)
            Text(settings.baseUrl, style = MaterialTheme.typography.bodyLarge)
            vm.stats?.let { Text("${it.tracks} tracks in the library") }
            Button(onClick = { showWeb = true }, Modifier.fillMaxWidth()) { Text("Open full web interface") }
            Text("Tagging, downloads, duplicates, recommendations, sync status and ⚙ Settings live in the web interface.",
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            OutlinedButton(onClick = { vm.refreshAll() }, Modifier.fillMaxWidth()) { Text("Refresh library") }
            TextButton(onClick = { vm.disconnect() }) { Text("Disconnect from this server") }
        }
        return
    }
    BackHandler { showWeb = false }
    val base = Uri.parse(settings.baseUrl)
    AndroidView(modifier = Modifier.fillMaxSize(), factory = { ctx ->
        settings.token?.let { tok ->
            val secure = if (base.scheme == "https") "; Secure" else ""
            CookieManager.getInstance().setCookie(settings.baseUrl, "ntt_session=${sessionValue(tok)}; Path=/; HttpOnly$secure; SameSite=Strict")
        }
        WebView(ctx).apply {
            this.settings.javaScriptEnabled = true      // the web UI needs JS
            this.settings.domStorageEnabled = true
            this.settings.allowFileAccess = false       // no access to the phone's files
            this.settings.allowContentAccess = false
            this.settings.mediaPlaybackRequiresUserGesture = true
            webViewClient = object : WebViewClient() {
                // Stay on the NoTrackTunes server; anything else opens in the normal browser.
                override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
                    val u = request.url
                    if (u.scheme == base.scheme && u.host == base.host && u.port == base.port) return false
                    runCatching { context.startActivity(Intent(Intent.ACTION_VIEW, u)) }
                    return true
                }
            }
            loadUrl(settings.baseUrl)
        }
    })
}
