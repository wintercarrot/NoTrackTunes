package app.notracktunes.ui

import android.annotation.SuppressLint
import android.content.Intent
import android.net.Uri
import android.webkit.CookieManager
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import android.Manifest
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.rememberScrollState
import android.content.pm.PackageManager
import android.os.Build
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.material.icons.filled.Devices
import androidx.compose.material.icons.automirrored.filled.VolumeDown
import androidx.compose.material.icons.automirrored.filled.VolumeUp
import androidx.compose.material.icons.filled.Download
import androidx.compose.material.icons.filled.Headphones
import androidx.compose.runtime.DisposableEffect
import androidx.compose.material3.AlertDialog
import androidx.compose.runtime.collectAsState
import androidx.core.content.ContextCompat
import app.notracktunes.data.LivePlayer
import app.notracktunes.data.mediaId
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
import androidx.compose.foundation.layout.systemBarsPadding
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
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.RepeatOne
import androidx.compose.material.icons.filled.Repeat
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
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.material3.Slider
import androidx.compose.material3.Surface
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
    fun pair(p: app.notracktunes.data.Pairing) {
        busy = true; err = null
        scope.launch { err = vm.connect(p.url, p.token, p.pin); busy = false }
    }
    val pending = vm.pendingPairing
    LaunchedEffect(pending) { if (pending != null) { vm.pendingPairing = null; pair(pending) } }
    val scan = rememberLauncherForActivityResult(com.journeyapps.barcodescanner.ScanContract()) { r ->
        val p = r.contents?.let { app.notracktunes.data.Pairing.parse(it) }
        if (p != null) pair(p) else if (r.contents != null) err = "That's not a NoTrackTunes pairing code"
    }
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).systemBarsPadding().padding(24.dp), verticalArrangement = Arrangement.Center) {
        Text("NoTrackTunes", style = MaterialTheme.typography.headlineMedium, color = MaterialTheme.colorScheme.primary)
        Spacer(Modifier.height(8.dp))
        Text("Connect to your NoTrackTunes server (laptop, NAS, or this phone).", style = MaterialTheme.typography.bodyMedium)
        Spacer(Modifier.height(20.dp))
        Button(onClick = {
            scan.launch(com.journeyapps.barcodescanner.ScanOptions()
                .setDesiredBarcodeFormats(com.journeyapps.barcodescanner.ScanOptions.QR_CODE)
                .setPrompt("Scan the code from ⚙ Settings → Encrypted access").setBeepEnabled(false).setOrientationLocked(false))
        }, enabled = !busy, modifier = Modifier.fillMaxWidth()) { Text("Scan pairing QR code") }
        Text("Encrypted and set up in one step. Show the code on your computer: ⚙ Settings → Encrypted access & paired devices.",
            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        Spacer(Modifier.height(16.dp))
        Text("Or enter it by hand", style = MaterialTheme.typography.titleSmall)
        OutlinedTextField(url, { url = it }, label = { Text("Server address") },
            placeholder = { Text("http://10.0.0.2:8411") }, singleLine = true,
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
        Text("🔒 The token is stored encrypted on this phone and only ever sent to this server.\n" +
            "Over WireGuard, Tailscale or your home Wi-Fi you can use the plain IP, e.g. http://10.0.0.2:8411 " +
            "(the VPN encrypts it). For anything else use https://.",
            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        Spacer(Modifier.height(28.dp))
        HorizontalDivider()
        Spacer(Modifier.height(16.dp))
        OutlinedButton(onClick = { vm.useLocalOnly() }, modifier = Modifier.fillMaxWidth()) { Text("Use without a server") }
        Text("Plays the music stored on this phone. Fully offline. You can connect a server later.",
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
    LaunchedEffect(settings) { vm.refreshAll() }
    LaunchedEffect(Unit) { kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) { vm.downloads.prune() } }
    LaunchedEffect(player.controller) { if (player.controller != null) vm.restoreQueue(player) }
    LaunchedEffect(player.isPlaying) { while (player.isPlaying) { player.refresh(); delay(500) } }
    // Notice quickly when the server goes away or comes back (and refresh when returning to the app).
    LaunchedEffect(settings) { while (true) { delay(15_000); vm.ping() } }
    val lifecycle = androidx.lifecycle.compose.LocalLifecycleOwner.current
    DisposableEffect(lifecycle) {
        val obs = androidx.lifecycle.LifecycleEventObserver { _, e -> if (e == androidx.lifecycle.Lifecycle.Event.ON_RESUME) vm.refreshAll() }
        lifecycle.lifecycle.addObserver(obs)
        onDispose { lifecycle.lifecycle.removeObserver(obs) }
    }
    var showDevices by remember { mutableStateOf(false) }
    if (showDevices) DevicesDialog(vm, player) { showDevices = false }
    val ctx = LocalContext.current
    LaunchedEffect(vm.message) { vm.message?.let { android.widget.Toast.makeText(ctx, it, android.widget.Toast.LENGTH_SHORT).show(); vm.message = null } }
    val progress by vm.downloads.progress.collectAsState()

    // Radio: keep adding similar songs near the end of the queue.
    LaunchedEffect(player.index, player.count, vm.radioOn) { vm.extendRadio(player) }
    // The server's folders changed (watch folders): reload the lists.
    DisposableEffect(Unit) {
        val live = (ctx.applicationContext as app.notracktunes.NttApp).live
        live.onLibraryChanged = { vm.refreshAll() }
        onDispose { live.onLibraryChanged = null }
    }
    // Phone music folders: notice new/removed files by themselves (like the server's watch folders).
    DisposableEffect(Unit) {
        val obs = object : android.database.ContentObserver(android.os.Handler(android.os.Looper.getMainLooper())) {
            override fun onChange(selfChange: Boolean) = vm.phoneMusicChanged()
        }
        runCatching { ctx.contentResolver.registerContentObserver(android.provider.MediaStore.Audio.Media.EXTERNAL_CONTENT_URI, true, obs) }
        onDispose { ctx.contentResolver.unregisterContentObserver(obs) }
    }
    vm.pendingPlay?.let { PlayWhereDialog(vm, player, it) }
    vm.tool?.let { t -> ToolScreen(vm, t, player) { vm.tool = null }; return }
    if (fullPlayer) {
        BackHandler { fullPlayer = false }
        PlayerScreen(player, vm) { fullPlayer = false }
        return
    }
    Scaffold(bottomBar = {
        Column {
            MiniPlayer(vm, player, onOpen = { fullPlayer = true }, onDevices = { showDevices = true })
            NavigationBar {
                Tab.entries.forEach { t ->
                    NavigationBarItem(selected = tab == t, onClick = { tab = t },
                        icon = { Icon(t.icon, null) }, label = { Text(if (t == Tab.Queue && Appearance.german) "Als Nächstes" else t.label, textAlign = androidx.compose.ui.text.style.TextAlign.Center) })
                }
            }
        }
    }) { pad ->
        Box(Modifier.padding(pad).fillMaxSize()) {
          Column(Modifier.fillMaxSize()) {
            // Banners sit above the content (never on top of the search or the list).
                val uiCtx = LocalContext.current
                val uiPrefs = remember { uiCtx.getSharedPreferences("ui", android.content.Context.MODE_PRIVATE) }
                var bannerClosed by rememberSaveable { mutableStateOf(false) }
                var bannerNever by remember { mutableStateOf(uiPrefs.getBoolean("hide_offline_banner", false)) }
                LaunchedEffect(vm.serverOnline) { if (vm.serverOnline == true) bannerClosed = false }
                if (vm.serverOnline == false && !bannerClosed && (vm.accessRevoked || !bannerNever)) Surface(color = MaterialTheme.colorScheme.secondaryContainer, modifier = Modifier.fillMaxWidth()) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f).padding(start = 12.dp, top = 8.dp, bottom = 4.dp)) {
                            Text(if (vm.accessRevoked) "This phone's access was removed on the server. Downloaded songs (✓) still play; to reconnect: More → Disconnect, then pair again."
                                 else "Server not reachable — playing the music on this phone (incl. downloaded songs). Switches back by itself.",
                                style = MaterialTheme.typography.bodySmall)
                            if (!vm.accessRevoked) TextButton(onClick = { bannerNever = true; uiPrefs.edit().putBoolean("hide_offline_banner", true).apply() },
                                contentPadding = androidx.compose.foundation.layout.PaddingValues(0.dp)) { Text("Don't show again") }
                        }
                        IconButton(onClick = { bannerClosed = true }) { Icon(Icons.Filled.Close, "Close") }
                    }
                }
                progress?.let { p ->
                    Surface(color = MaterialTheme.colorScheme.primaryContainer, modifier = Modifier.fillMaxWidth()) {
                        Row(Modifier.padding(horizontal = 12.dp, vertical = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                            Text(if (p.done < p.total) "Downloading ${p.done + 1}/${p.total}: ${p.current ?: ""}"
                                 else "Downloaded ${p.total - p.failed} songs" + if (p.failed > 0) " (${p.failed} failed)" else "",
                                Modifier.weight(1f), style = MaterialTheme.typography.bodySmall, maxLines = 1, overflow = TextOverflow.Ellipsis)
                            TextButton(onClick = { if (p.done < p.total) vm.downloads.cancel() else vm.downloads.clearProgress() }) {
                                Text(if (p.done < p.total) "Stop" else "OK")
                            }
                        }
                    }
                }
            val searchable = tab == Tab.Library || tab == Tab.Albums || tab == Tab.Playlists
            if (searchable) GlobalSearchBar(vm)
            Box(Modifier.weight(1f).fillMaxWidth()) {
                if (searchable && vm.searchText.isNotBlank()) SearchScreen(vm, player)
                else when (tab) {
                    Tab.Library -> LibraryTab(vm, player)
                    Tab.Albums -> AlbumsTab(vm, player)
                    Tab.Playlists -> PlaylistsTab(vm, player)
                    Tab.Queue -> QueueTab(vm, player)
                    Tab.More -> MoreTab(vm, settings, player)
                }
            }
          }
            vm.error?.let { ErrorBanner(it) { vm.error = null } }
            player.error?.let { ErrorBanner(it) { player.dismissError() } }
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

// ---------------------------------------------------------------- player

/** The device the phone is showing: an explicit choice, or (Spotify-style) whatever plays elsewhere while the phone is idle. */
@Composable
fun rememberRemote(vm: MainViewModel, player: PlayerConnection): LivePlayer? {
    val players by vm.livePlayers.collectAsState()
    val me by vm.liveMe.collectAsState()
    val others = players.filter { it.id != me }
    vm.target?.let { t -> others.firstOrNull { it.id == t }?.let { return it } }
    if (player.isPlaying) return null
    return others.firstOrNull { !it.state.paused && it.state.title != null }
}

@Composable
fun MiniPlayer(vm: MainViewModel, player: PlayerConnection, onOpen: () -> Unit, onDevices: () -> Unit) {
    val remote = rememberRemote(vm, player)
    val output = rememberOutputName()
    if (player.count == 0 && remote == null) return
    // Remote position advances locally between the device's reports.
    var now by remember { mutableStateOf(System.currentTimeMillis() / 1000.0) }
    LaunchedEffect(remote?.id, remote?.state?.paused) { while (remote != null && !remote.state.paused) { now = System.currentTimeMillis() / 1000.0; delay(1000) } }
    Surface(tonalElevation = 3.dp) {
        Column {
            val frac = if (remote != null) {
                val st = remote.state
                val pos = st.position + if (!st.paused && st.updated > 0) (now - st.updated).coerceAtLeast(0.0) else 0.0
                if (st.duration > 0) (pos / st.duration).toFloat() else 0f
            } else if (player.duration > 0) player.position.toFloat() / player.duration else 0f
            LinearProgressIndicator(progress = { frac.coerceIn(0f, 1f) }, Modifier.fillMaxWidth().height(2.dp))
            Row(Modifier.fillMaxWidth().clickable(onClick = onOpen).padding(start = 12.dp, end = 12.dp, top = 8.dp),
                verticalAlignment = Alignment.CenterVertically) {
                if (remote != null) Cover(vm.coverUrl(remote.state.trackId), Modifier.size(44.dp))
                else Cover(player.artworkUri, Modifier.size(44.dp), player.artworkData)
                Spacer(Modifier.width(10.dp))
                Column(Modifier.weight(1f)) {
                    Text((if (remote != null) remote.state.title else player.title) ?: "", maxLines = 1, overflow = TextOverflow.Ellipsis, fontWeight = FontWeight.SemiBold)
                    Text((if (remote != null) remote.state.artist else player.artist) ?: "", maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.bodySmall)
                }
                val playing = if (remote != null) !remote.state.paused else player.isPlaying
                IconButton(onClick = {
                    if (remote != null) vm.remote(remote.id, "toggle") else player.controller?.let { if (it.isPlaying) it.pause() else it.play() }
                }) { Icon(if (playing) Icons.Filled.Pause else Icons.Filled.PlayArrow, "Play/pause") }
                IconButton(onClick = { if (remote != null) vm.remote(remote.id, "next") else player.controller?.seekToNextMediaItem() }) {
                    Icon(Icons.Filled.SkipNext, "Next")
                }
            }
            // Which device is playing (tap to switch), like Spotify's "Playing on …".
            Row(Modifier.fillMaxWidth().clickable(onClick = onDevices).padding(start = 12.dp, end = 16.dp, bottom = 6.dp),
                horizontalArrangement = Arrangement.End, verticalAlignment = Alignment.CenterVertically) {
                Icon(if (remote != null) Icons.Filled.Devices else Icons.Filled.Headphones, null, Modifier.size(16.dp),
                    tint = MaterialTheme.colorScheme.primary)
                Spacer(Modifier.width(6.dp))
                Text(when {
                        remote == null -> "This phone · $output"
                        vm.target == remote.id -> "Controlling ${remote.name} · songs you tap play there"
                        else -> "${remote.name} is playing · tap to choose"
                    },
                    style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.primary, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
        }
    }
}

@Composable
fun PlayerScreen(player: PlayerConnection, vm: MainViewModel, onClose: () -> Unit) {
    var showDevices by remember { mutableStateOf(false) }
    if (showDevices) DevicesDialog(vm, player) { showDevices = false }
    val remote = rememberRemote(vm, player)
    if (remote != null) { RemotePlayerScreen(vm, remote, onClose) { showDevices = true }; return }
    val lyricsToggle = rememberSaveable { mutableStateOf(false) }
    var dragging by remember { mutableStateOf(false) }
    var dragValue by remember { mutableFloatStateOf(0f) }
    val c = player.controller
    Column(Modifier.fillMaxSize().background(MaterialTheme.colorScheme.background).systemBarsPadding().padding(24.dp),
        horizontalAlignment = Alignment.CenterHorizontally) {
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
            IconButton(onClick = onClose) { Icon(Icons.Filled.KeyboardArrowDown, "Close") }
            Row {
                SleepButton()
                if (!vm.localOnly) TextButton(onClick = { lyricsToggle.value = !lyricsToggle.value }) { Text(if (lyricsToggle.value) "Cover" else "Lyrics") }
                if (!vm.localOnly) TextButton(onClick = { showDevices = true }) { Icon(Icons.Filled.Devices, null); Spacer(Modifier.width(6.dp)); Text("Devices") }
            }
        }
        val showLyrics = lyricsToggle.value
        val trackId = player.currentId?.toIntOrNull()
        if (showLyrics) {
            LyricsPanel(vm, trackId, player.position, Modifier.weight(1f).fillMaxWidth()) { ms -> c?.seekTo(ms); player.refresh() }
        } else {
            Spacer(Modifier.weight(1f))
            Cover(player.artworkUri, Modifier.size(280.dp), player.artworkData)
        }
        Spacer(Modifier.height(if (showLyrics) 12.dp else 32.dp))
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(player.title ?: "Nothing playing", Modifier.weight(1f, fill = false), style = MaterialTheme.typography.headlineSmall,
                maxLines = 2, overflow = TextOverflow.Ellipsis)
            val cur = vm.known(trackId)
            if (trackId != null && trackId > 0 && !vm.localOnly && vm.serverOnline != false) {
                var rating by remember { mutableStateOf(false) }
                if (rating) RatingDialog(player.title ?: "Song", cur?.rating ?: 0, { rating = false }) { r -> vm.rate(cur ?: app.notracktunes.data.Track(trackId), rating = r) }
                IconButton(onClick = { vm.rate(cur ?: app.notracktunes.data.Track(trackId), loved = cur?.loved != 1) }) {
                    Text(if (cur?.loved == 1) "❤" else "♡", style = MaterialTheme.typography.titleLarge,
                        color = if (cur?.loved == 1) androidx.compose.ui.graphics.Color(0xFFE0245E) else MaterialTheme.colorScheme.onSurfaceVariant)
                }
                TextButton(onClick = { rating = true }) { Text(if ((cur?.rating ?: 0) > 0) "★".repeat(cur!!.rating) else "☆ Rate") }
            }
        }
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
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            val on = MaterialTheme.colorScheme.primary; val off = MaterialTheme.colorScheme.onSurfaceVariant
            IconButton(onClick = { player.toggleShuffle() }) {
                Icon(Icons.Filled.Shuffle, if (player.shuffle) "Shuffle on" else "Shuffle off", tint = if (player.shuffle) on else off)
            }
            IconButton(onClick = { c?.seekToPrevious() }) { Icon(Icons.Filled.SkipPrevious, "Previous", Modifier.size(36.dp)) }
            FilledIconButton(onClick = { c?.let { if (it.isPlaying) it.pause() else it.play() } }, Modifier.size(72.dp)) {
                Icon(if (player.isPlaying) Icons.Filled.Pause else Icons.Filled.PlayArrow, "Play/pause", Modifier.size(40.dp))
            }
            IconButton(onClick = { c?.seekToNextMediaItem() }) { Icon(Icons.Filled.SkipNext, "Next", Modifier.size(36.dp)) }
            IconButton(onClick = { player.cycleRepeat() }) {
                Icon(if (player.repeat == androidx.media3.common.Player.REPEAT_MODE_ONE) Icons.Filled.RepeatOne else Icons.Filled.Repeat,
                    when (player.repeat) { androidx.media3.common.Player.REPEAT_MODE_ALL -> "Repeat all"; androidx.media3.common.Player.REPEAT_MODE_ONE -> "Repeat this song"; else -> "Repeat off" },
                    tint = if (player.repeat != androidx.media3.common.Player.REPEAT_MODE_OFF) on else off)
            }
        }
        Spacer(Modifier.height(16.dp))
        val volume = rememberSystemVolume()
        Row(verticalAlignment = Alignment.CenterVertically) {
            Icon(Icons.AutoMirrored.Filled.VolumeDown, null, tint = MaterialTheme.colorScheme.onSurfaceVariant)
            Slider(value = volume.value, onValueChange = { volume.set(it) }, modifier = Modifier.weight(1f).padding(horizontal = 8.dp))
            Icon(Icons.AutoMirrored.Filled.VolumeUp, null, tint = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        Spacer(Modifier.weight(1.5f))
    }
}

/** Loads the lyrics of [trackId] (cached on the phone) and offers an online search if the server allows it. */
@Composable
private fun LyricsPanel(vm: MainViewModel, trackId: Int?, positionMs: Long, modifier: Modifier, seek: (Long) -> Unit) {
    var lyrics by remember { mutableStateOf<app.notracktunes.data.Lyrics?>(null) }
    var loaded by remember { mutableStateOf(false) }
    var online by remember(trackId) { mutableStateOf(false) }
    LaunchedEffect(trackId, online) {
        loaded = false; lyrics = null
        if (trackId != null) lyrics = vm.lyrics(trackId, online)
        loaded = true
    }
    LyricsView(lyrics, loaded, trackId != null, positionMs, modifier, seek,
        searchOnline = if (vm.lyricsOnline && vm.serverOnline != false && !online) ({ online = true }) else null,
        searchedOnline = online, onlineOff = !vm.lyricsOnline)
}

/** Lyrics; synced lines follow the music and can be tapped to jump there. */
@Composable
private fun LyricsView(lyrics: app.notracktunes.data.Lyrics?, loaded: Boolean, hasTrack: Boolean, positionMs: Long, modifier: Modifier,
                       seek: (Long) -> Unit, searchOnline: (() -> Unit)? = null, searchedOnline: Boolean = false, onlineOff: Boolean = false) {
    val synced = lyrics?.synced
    val current = synced?.let { s -> s.indexOfLast { it.t * 1000 <= positionMs + 200 } } ?: -1
    val listState = androidx.compose.foundation.lazy.rememberLazyListState()
    LaunchedEffect(current) { if (current > 2) listState.animateScrollToItem(current - 2) else if (current >= 0) listState.animateScrollToItem(0) }
    Box(modifier, contentAlignment = Alignment.Center) {
        when {
            !hasTrack -> Text("Nothing playing", color = MaterialTheme.colorScheme.onSurfaceVariant)
            !loaded -> androidx.compose.material3.CircularProgressIndicator()
            lyrics == null -> Column(horizontalAlignment = Alignment.CenterHorizontally) {
                Text(if (searchedOnline) "LRCLIB doesn't have lyrics for this song either."
                     else "No lyrics for this song.\nAdd them to the song's tags, or put a .lrc file with the same name next to it." +
                          if (onlineOff) "\n\nOr turn on “Lyrics from LRCLIB” in the server's Settings to fetch them online." else "",
                    color = MaterialTheme.colorScheme.onSurfaceVariant, textAlign = androidx.compose.ui.text.style.TextAlign.Center)
                searchOnline?.let { Spacer(Modifier.height(12.dp)); OutlinedButton(onClick = it) { Text("Search LRCLIB again") } }
            }
            synced != null -> LazyColumn(state = listState, modifier = Modifier.fillMaxSize()) {
                itemsIndexed(synced) { i, l ->
                    Text(l.line.ifBlank { "♪" }, Modifier.fillMaxWidth().clickable { seek((l.t * 1000).toLong()) }.padding(vertical = 6.dp),
                        style = MaterialTheme.typography.titleMedium,
                        fontWeight = if (i == current) FontWeight.Bold else FontWeight.Normal,
                        color = if (i == current) MaterialTheme.colorScheme.onSurface else MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.7f))
                }
            }
            else -> Text(lyrics.plain ?: "", Modifier.fillMaxSize().verticalScroll(rememberScrollState()), style = MaterialTheme.typography.bodyLarge)
        }
    }
}

/** The big player while another device plays: its song, seek, controls, volume and the shared queue. */
@Composable
private fun RemotePlayerScreen(vm: MainViewModel, remote: LivePlayer, onClose: () -> Unit, onDevices: () -> Unit) {
    val st = remote.state
    var now by remember { mutableStateOf(System.currentTimeMillis() / 1000.0) }
    LaunchedEffect(remote.id, st.paused) { while (!st.paused) { now = System.currentTimeMillis() / 1000.0; delay(500) } }
    LaunchedEffect(remote.id, st.trackId) { vm.refreshQueue() }
    val pos = (st.position + if (!st.paused && st.updated > 0) (now - st.updated).coerceAtLeast(0.0) else 0.0).coerceAtMost(st.duration.takeIf { it > 0 } ?: Double.MAX_VALUE)
    var drag by remember { mutableStateOf<Float?>(null) }
    var showLyrics by rememberSaveable { mutableStateOf(false) }
    val q = vm.serverQueue
    LazyColumn(Modifier.fillMaxSize().background(MaterialTheme.colorScheme.background).systemBarsPadding().padding(horizontal = 24.dp),
        horizontalAlignment = Alignment.CenterHorizontally) {
        item {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                IconButton(onClick = onClose) { Icon(Icons.Filled.KeyboardArrowDown, "Close") }
                Row {
                    TextButton(onClick = { showLyrics = !showLyrics }) { Text(if (showLyrics) "Cover" else "Lyrics") }
                    TextButton(onClick = onDevices) { Icon(Icons.Filled.Devices, null); Spacer(Modifier.width(6.dp)); Text(remote.name) }
                }
            }
            Spacer(Modifier.height(16.dp))
            if (showLyrics) LyricsPanel(vm, st.trackId, (pos * 1000).toLong(), Modifier.fillMaxWidth().height(320.dp)) { ms -> vm.remoteSeek(remote.id, ms / 1000.0) }
            else Cover(vm.coverUrl(st.trackId), Modifier.size(260.dp))
            Spacer(Modifier.height(24.dp))
            Text(st.title ?: "Nothing playing", style = MaterialTheme.typography.headlineSmall, maxLines = 2, overflow = TextOverflow.Ellipsis)
            Text(st.artist ?: "", color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1)
            Text(if (vm.target == remote.id) "Controlling ${remote.name} · songs you tap play there" else "${remote.name} is playing · you're watching",
                style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.primary)
            Spacer(Modifier.height(16.dp))
            val frac = if (st.duration > 0) (pos / st.duration).toFloat() else 0f
            Slider(value = drag ?: frac.coerceIn(0f, 1f), onValueChange = { drag = it },
                onValueChangeFinished = { drag?.let { vm.remoteSeek(remote.id, it * st.duration) }; drag = null })
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                Text(fmtSec(drag?.let { it * st.duration } ?: pos).ifEmpty { "0:00" }, style = MaterialTheme.typography.bodySmall)
                Text(fmtSec(st.duration), style = MaterialTheme.typography.bodySmall)
            }
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(24.dp)) {
                IconButton(onClick = { vm.remote(remote.id, "prev") }) { Icon(Icons.Filled.SkipPrevious, "Previous", Modifier.size(36.dp)) }
                FilledIconButton(onClick = { vm.remote(remote.id, "toggle") }, Modifier.size(72.dp)) {
                    Icon(if (st.paused) Icons.Filled.PlayArrow else Icons.Filled.Pause, "Play/pause", Modifier.size(40.dp))
                }
                IconButton(onClick = { vm.remote(remote.id, "next") }) { Icon(Icons.Filled.SkipNext, "Next", Modifier.size(36.dp)) }
            }
            RemoteVolume(vm, remote)
            if (q != null && q.tracks.isNotEmpty()) {
                Spacer(Modifier.height(12.dp))
                Text("Queue", Modifier.fillMaxWidth(), style = MaterialTheme.typography.titleSmall)
            }
        }
        if (q != null) itemsIndexed(q.tracks) { i, t ->
            val current = t.id == st.trackId
            Column(Modifier.fillMaxWidth().clickable { vm.remoteLoad(remote.id, i) }.padding(vertical = 8.dp)) {
                Text(t.title ?: "?", color = if (current) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurface,
                    fontWeight = if (current) FontWeight.SemiBold else FontWeight.Normal, maxLines = 1, overflow = TextOverflow.Ellipsis)
                Text(t.artist ?: "", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1)
            }
        }
    }
}

// ---------------------------------------------------------------- devices (remote control / play elsewhere)

@Composable
fun DevicesDialog(vm: MainViewModel, player: PlayerConnection, onDismiss: () -> Unit) {
    val players by vm.livePlayers.collectAsState()
    val me by vm.liveMe.collectAsState()
    val others = players.filter { it.id != me }
    val devices = others.filter { !it.isSpeakers }
    val speakers = others.filter { it.isSpeakers }
    // One rule everywhere: tapping a device makes it the place where music plays; what's playing now moves along.
    val pick: (String?) -> Unit = { id -> pickDevice(vm, player, players, me, id) }
    AlertDialog(onDismissRequest = onDismiss, confirmButton = { TextButton(onClick = onDismiss) { Text("Close") } },
        title = { Text("Devices") },
        text = {
            LazyColumn {
                item {
                    val context = LocalContext.current
                    Text("This phone", style = MaterialTheme.typography.titleSmall)
                    Row(Modifier.fillMaxWidth().clickable { pick(null) }.padding(vertical = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            Text("📱 ${rememberOutputName()}", fontWeight = if (vm.target == null) FontWeight.SemiBold else FontWeight.Normal)
                            Text(player.title?.let { (if (player.isPlaying) "Playing: " else "Paused: ") + it } ?: "Idle",
                                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1)
                        }
                        TextButton(onClick = { openOutputSwitcher(context) }) { Text("Bluetooth…") }
                    }
                    Spacer(Modifier.height(12.dp))
                    Text("Play on another device", style = MaterialTheme.typography.titleSmall)
                    Text("Tap a device to play there: what's playing moves along, and songs you tap play there. The buttons only control it.", style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant)
                    var where by remember { mutableStateOf(vm.tapWhere) }
                    Spacer(Modifier.height(8.dp))
                    Text("When another device is playing and you tap a song:", style = MaterialTheme.typography.bodySmall)
                    // One option per line: three chips side by side got squeezed and wrapped in the dialog.
                    listOf("ask" to "Ask every time", "there" to "Play it there (one stream)", "here" to "Also play on this phone (two streams)").forEach { (k, l) ->
                        Row(Modifier.fillMaxWidth().clickable { where = k; vm.tapWhere = k }.padding(vertical = 2.dp), verticalAlignment = Alignment.CenterVertically) {
                            androidx.compose.material3.RadioButton(selected = where == k, onClick = { where = k; vm.tapWhere = k })
                            Text(l, style = MaterialTheme.typography.bodyMedium)
                        }
                    }
                    if (vm.localOnly) Text("Other computers and phones are reached through your NoTrackTunes server. Sonos speakers on this Wi-Fi work without it (below).", Modifier.padding(top = 8.dp), color = MaterialTheme.colorScheme.error)
                    else if (me == null) Text("Not connected to the server's live service.", Modifier.padding(top = 8.dp), color = MaterialTheme.colorScheme.error)
                    else if (devices.isEmpty()) Text("No other devices online. Open NoTrackTunes in a browser or on another phone.", Modifier.padding(top = 8.dp))
                }
                items(devices, key = { it.id }) { p -> DeviceRow(vm, p, pick) }
                // Sonos straight from the phone: always possible, the only way without the server.
                if (vm.localOnly || speakers.none { it.kind == "sonos" && !it.id.startsWith("direct:") }) item {
                    val searching by vm.sonosSearching.collectAsState()
                    val msg by vm.sonosMessage.collectAsState()
                    Spacer(Modifier.height(16.dp))
                    Text("Sonos on this Wi-Fi", style = MaterialTheme.typography.titleSmall)
                    Text("The phone finds and controls the speakers itself and plays the songs stored on it (phone files and downloads). Stays on your network.",
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    TextButton(onClick = { vm.searchSonos() }, enabled = !searching) { Text(if (searching) "Searching…" else "Search for Sonos speakers") }
                    msg?.let { Text(it, style = MaterialTheme.typography.bodySmall) }
                }
                if (speakers.isNotEmpty()) {
                    item {
                        Spacer(Modifier.height(16.dp))
                        Text("Speakers", style = MaterialTheme.typography.titleSmall)
                        Text("Sonos speakers and multi-room (Snapcast, all in sync).", style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                    items(speakers, key = { it.id }) { p -> DeviceRow(vm, p, pick) }
                }
            }
        })
}

@Composable
private fun DeviceRow(vm: MainViewModel, p: LivePlayer, pick: (String?) -> Unit) {
    val st = p.state
    val shown = vm.target == p.id
    Column(Modifier.fillMaxWidth().clickable { pick(if (shown) null else p.id) }.padding(vertical = 8.dp)) {
        Text((if (p.isSpeakers) "🏠 " else if (p.kind == "phone") "📱 " else "💻 ") + p.name + if (shown) "  ✓ selected" else "",
            fontWeight = FontWeight.SemiBold, color = if (shown) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurface)
        Text(st.title?.let { (if (st.paused) "Paused: " else "Playing: ") + it } ?: "Idle",
            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis)
        st.error?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error, maxLines = 3) }
        Row(verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = { vm.remote(p.id, "prev") }) { Icon(Icons.Filled.SkipPrevious, "Previous") }
            IconButton(onClick = { vm.remote(p.id, "toggle") }) { Icon(if (st.paused) Icons.Filled.PlayArrow else Icons.Filled.Pause, "Play/pause") }
            IconButton(onClick = { vm.remote(p.id, "next") }) { Icon(Icons.Filled.SkipNext, "Next") }
            Spacer(Modifier.weight(1f))
            if (!shown) TextButton(onClick = { pick(p.id) }) { Text("Play there") }
        }
        RemoteVolume(vm, p)
    }
}

/** Make [id] (null = this phone) the playing device; whatever plays on the current one continues there. */
private fun pickDevice(vm: MainViewModel, player: PlayerConnection, players: List<LivePlayer>, me: String?, id: String?) {
    if (id?.startsWith("direct:") == true || vm.target?.startsWith("direct:") == true) return vm.switchDirect(player, id)
    val source = vm.target ?: me
    val dest = id ?: me
    val playing = if (vm.target == null) player.isPlaying
        else players.firstOrNull { it.id == vm.target }?.state?.let { !it.paused && it.title != null } == true
    if (source != null && dest != null && source != dest && playing) vm.transfer(source, dest)
    vm.target = id
}

/** A song was tapped while another device plays: on that device (one stream), or here as well (two streams)? */
@Composable
fun PlayWhereDialog(vm: MainViewModel, player: PlayerConnection, p: MainViewModel.PendingPlay) {
    var keep by remember { mutableStateOf(false) }
    val done = { where: String ->
        if (keep) vm.tapWhere = where
        vm.pendingPlay = null
        vm.play(player, p.list, p.index, where)
    }
    AlertDialog(onDismissRequest = { vm.pendingPlay = null },
        title = { Text("Where should it play?") },
        text = {
            Column {
                Text("${p.deviceName} is playing right now.")
                Spacer(Modifier.height(8.dp))
                Row(Modifier.fillMaxWidth().clickable { keep = !keep }, verticalAlignment = Alignment.CenterVertically) {
                    androidx.compose.material3.Checkbox(checked = keep, onCheckedChange = { keep = it })
                    Text("Remember (change it in Devices)")
                }
            }
        },
        confirmButton = { TextButton(onClick = { done("there") }) { Text("On ${p.deviceName}") } },
        dismissButton = { TextButton(onClick = { done("here") }) { Text("Also on this phone") } })
}

/** Volume of another device; follows its reports, but keeps the dragged value while you're sliding. */
@Composable
fun RemoteVolume(vm: MainViewModel, p: LivePlayer) {
    val reported = p.state.volume ?: return
    var drag by remember(p.id) { mutableStateOf<Float?>(null) }
    var lastSent by remember(p.id) { mutableStateOf(0L) }
    Row(verticalAlignment = Alignment.CenterVertically) {
        Icon(Icons.AutoMirrored.Filled.VolumeDown, null, Modifier.size(18.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
        Slider(value = drag ?: reported.toFloat(), modifier = Modifier.weight(1f).padding(horizontal = 6.dp),
            onValueChange = { v ->
                drag = v
                val now = System.currentTimeMillis()
                if (now - lastSent > 150) { lastSent = now; vm.remoteVolume(p.id, v) }  // don't flood the hub
            },
            onValueChangeFinished = { drag?.let { vm.remoteVolume(p.id, it) }; drag = null })
        Icon(Icons.AutoMirrored.Filled.VolumeUp, null, Modifier.size(18.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

/** Two-way sync: pending offline changes + uploading songs that are only on the phone. */
@Composable
private fun PhoneSync(vm: MainViewModel) {
    val context = LocalContext.current
    val ob by vm.outbox.collectAsState()
    val pending = ob.plays.size + ob.edits.size + ob.appends.size
    val perm = if (Build.VERSION.SDK_INT >= 33) Manifest.permission.READ_MEDIA_AUDIO else Manifest.permission.READ_EXTERNAL_STORAGE
    val ask = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok -> if (ok) vm.uploadPhoneMusic() }
    Text("Phone → server", style = MaterialTheme.typography.titleSmall)
    Text(if (pending > 0) "$pending changes made while the server was away (plays, playlist edits) will be sent when it's back."
         else "Plays and playlist edits made while the server is away are sent later and merged automatically.",
        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    if (ob.uploads.isNotEmpty()) {
        Text("Uploading: ${ob.uploaded + ob.skipped} of ${ob.uploadTotal} (${ob.skipped} already there)", style = MaterialTheme.typography.bodySmall)
        TextButton(onClick = { vm.cancelUploads() }) { Text("Stop uploading") }
    } else {
        OutlinedButton(onClick = {
            if (ContextCompat.checkSelfPermission(context, perm) == PackageManager.PERMISSION_GRANTED) vm.uploadPhoneMusic() else ask.launch(perm)
        }, Modifier.fillMaxWidth()) { Text("Upload this phone's music to the server") }
        Text((if (ob.uploadTotal > 0) "Last upload: ${ob.uploaded} added, ${ob.skipped} already there. " else "") +
            "Copies songs that are only on this phone into your library. Needs “Uploads from your phone” turned on in ⚙ Settings on the server.",
            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

@Composable
private fun StayReachable() {
    val context = LocalContext.current
    var on by remember { mutableStateOf(app.notracktunes.playback.ReachableService.enabled(context)) }
    Row(verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text("Stay reachable when the app is closed", style = MaterialTheme.typography.titleSmall)
            Text("Your other devices can see this phone and start music on it. Shows a silent notification and uses a little battery.",
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        androidx.compose.material3.Switch(checked = on, onCheckedChange = {
            on = it; app.notracktunes.playback.ReachableService.set(context, it)
        })
    }
}

/** 🌙 in the player: stop after X minutes or at the end of the song. */
@Composable
fun SleepButton() {
    val st by app.notracktunes.playback.SleepTimer.state.collectAsState()
    var open by remember { mutableStateOf(false) }
    var now by remember { mutableStateOf(System.currentTimeMillis()) }
    LaunchedEffect(st) { while (st.endsAt != null) { now = System.currentTimeMillis(); delay(10_000) } }
    Box {
        TextButton(onClick = { open = true }) {
            Text(when { st.endOfSong -> "🌙 song"; st.endsAt != null -> "🌙 ${((st.endsAt!! - now) / 60_000 + 1)}′"; else -> "🌙" })
        }
        androidx.compose.material3.DropdownMenu(open, { open = false }) {
            listOf(15, 30, 45, 60, 90).forEach { m ->
                androidx.compose.material3.DropdownMenuItem({ Text("Stop in $m minutes") }, { open = false; app.notracktunes.playback.SleepTimer.start(m) })
            }
            androidx.compose.material3.DropdownMenuItem({ Text("Stop at the end of this song") }, { open = false; app.notracktunes.playback.SleepTimer.endOfSong() })
            if (st.active) androidx.compose.material3.DropdownMenuItem({ Text("Turn off the sleep timer") }, { open = false; app.notracktunes.playback.SleepTimer.cancel() })
        }
    }
}

@Composable
private fun SleepAlarm(vm: MainViewModel) {
    val context = LocalContext.current
    val A = app.notracktunes.playback.Alarm
    var cfg by remember { mutableStateOf(A.load(context)) }
    var pickTime by remember { mutableStateOf(false) }
    var pickSource by remember { mutableStateOf(false) }
    fun save(c: app.notracktunes.playback.Alarm.Config) { cfg = c; A.save(context, c) }
    Text("Sleep timer: 🌙 in the big player.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    Row(Modifier.fillMaxWidth().clickable { save(cfg.copy(on = !cfg.on)) }, verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text("Wake up to music")
            Text(if (cfg.on) "%02d:%02d · %s · %s".format(cfg.hour, cfg.minute, cfg.sourceName, if (cfg.daily) "every day" else "once")
                 else "Off", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        androidx.compose.material3.Switch(cfg.on, { save(cfg.copy(on = it)) })
    }
    if (cfg.on && !A.canSchedule(context)) {
        Text("Allow “Alarms & reminders” for NoTrackTunes so the alarm can ring.", color = MaterialTheme.colorScheme.error,
            style = MaterialTheme.typography.bodySmall)
        OutlinedButton(onClick = {
            context.startActivity(android.content.Intent(android.provider.Settings.ACTION_REQUEST_SCHEDULE_EXACT_ALARM,
                android.net.Uri.parse("package:" + context.packageName)))
        }) { Text("Open settings") }
    }
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        OutlinedButton(onClick = { pickTime = true }) { Text("⏰ %02d:%02d".format(cfg.hour, cfg.minute)) }
        OutlinedButton(onClick = { pickSource = true }, Modifier.weight(1f)) { Text(cfg.sourceName, maxLines = 1, overflow = TextOverflow.Ellipsis) }
    }
    Row(verticalAlignment = Alignment.CenterVertically) {
        androidx.compose.material3.Checkbox(cfg.daily, { save(cfg.copy(daily = it)) }); Text("Every day")
    }
    Text("Starts quietly and gets louder over a minute. Plays from the server, or your downloaded songs / the phone's music if the server can't be reached.",
        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    if (pickTime) {
        val state = androidx.compose.material3.rememberTimePickerState(cfg.hour, cfg.minute, true)
        androidx.compose.material3.AlertDialog(onDismissRequest = { pickTime = false },
            confirmButton = { TextButton(onClick = { pickTime = false; save(cfg.copy(hour = state.hour, minute = state.minute, on = true)) }) { Text("Set") } },
            dismissButton = { TextButton(onClick = { pickTime = false }) { Text("Cancel") } },
            text = { androidx.compose.material3.TimePicker(state) })
    }
    if (pickSource) {
        val options = buildList {
            add("shuffle" to "Shuffle all")
            if (!vm.localOnly) {
                add("favourites" to "❤ Favourites")
                vm.playlists.forEach { add("playlist:${it.id}" to it.name) }
                vm.smartLists.forEach { add("smart:${it.id}" to "✨ ${it.name}") }
            }
        }
        androidx.compose.material3.AlertDialog(onDismissRequest = { pickSource = false },
            confirmButton = { TextButton(onClick = { pickSource = false }) { Text("Close") } },
            title = { Text("Wake up to…") },
            text = {
                androidx.compose.foundation.lazy.LazyColumn {
                    items(options.size) { i ->
                        val (key, name) = options[i]
                        Text(name, Modifier.fillMaxWidth().clickable { pickSource = false; save(cfg.copy(source = key, sourceName = name)) }
                            .padding(vertical = 12.dp))
                    }
                }
            })
    }
}

@Composable
private fun PhoneFolders(vm: MainViewModel) {
    val context = LocalContext.current
    val L = app.notracktunes.data.LocalLibrary
    var all by remember { mutableStateOf(L.allAudio(context)) }
    var min by remember { mutableStateOf(L.minSeconds(context)) }
    var hidden by remember { mutableStateOf(L.excluded(context)) }
    Text("NoTrackTunes shows the music from every folder (internal storage and SD card). Browse them in Library → Folders.",
        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    Row(Modifier.fillMaxWidth().clickable { all = !all; L.setAllAudio(context, all); vm.refreshAll() }, verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text("Include all audio")
            Text("Also recordings, podcasts and audiobooks that Android doesn't count as music.", style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        androidx.compose.material3.Switch(all, { all = it; L.setAllAudio(context, it); vm.refreshAll() })
    }
    Text("Skip short files", style = MaterialTheme.typography.bodyMedium)
    Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        listOf(0 to "Off", 10 to "< 10 s", 30 to "< 30 s", 60 to "< 1 min").forEach { (v, l) ->
            androidx.compose.material3.FilterChip(min == v, { min = v; L.setMinSeconds(context, v); vm.refreshAll() }, label = { Text(l) })
        }
    }
    if (hidden.isNotEmpty()) {
        Text("Hidden folders", style = MaterialTheme.typography.bodyMedium)
        hidden.sorted().forEach { f ->
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(f.removePrefix("/storage/emulated/0"), Modifier.weight(1f), style = MaterialTheme.typography.bodySmall, maxLines = 2)
                TextButton(onClick = { vm.unhideFolder(f); hidden = hidden - f }) { Text("Show") }
            }
        }
    }
    OutlinedButton(onClick = { vm.rescanPhone() }, Modifier.fillMaxWidth()) { Text("Rescan phone for new music") }
}

@Composable
private fun VolumeLeveling() {
    val context = LocalContext.current
    var mode by remember { mutableStateOf(app.notracktunes.playback.ReplayGain.mode(context)) }
    Text("Volume leveling (ReplayGain)", style = MaterialTheme.typography.titleSmall)
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        listOf("off" to "Off", "track" to "Per song", "album" to "Per album").forEach { (v, label) ->
            androidx.compose.material3.FilterChip(selected = mode == v, label = { Text(label) }, onClick = {
                mode = v; app.notracktunes.playback.ReplayGain.setMode(context, v)
            })
        }
    }
    Text("Uses the ReplayGain tags in your files so songs play at a similar loudness. Applies from the next song.",
        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
}

// ---------------------------------------------------------------- more (web UI)

/** Same derivation as the server's session cookie (HMAC-SHA256(token, "ntt-session-v1")),
 *  so the web view is signed in without ever putting the raw token in a cookie. */
private fun sessionValue(token: String): String {
    val mac = Mac.getInstance("HmacSHA256").apply { init(SecretKeySpec(token.toByteArray(), "HmacSHA256")) }
    return mac.doFinal("ntt-session-v1".toByteArray()).joinToString("") { "%02x".format(it) }
}

/** A titled card; [collapsed] groups start folded (for rarely needed settings). */
@Composable
private fun Group(title: String, collapsed: Boolean = false, content: @Composable ColumnScope.() -> Unit) {
    var open by rememberSaveable(title) { mutableStateOf(!collapsed) }
    Surface(tonalElevation = 1.dp, shape = MaterialTheme.shapes.medium, modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Row(Modifier.fillMaxWidth().clickable(enabled = collapsed) { open = !open }, verticalAlignment = Alignment.CenterVertically) {
                Text(title, style = MaterialTheme.typography.titleMedium, modifier = Modifier.weight(1f))
                if (collapsed) Text(if (open) "▾" else "▸", color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            if (open) content()
        }
    }
}

@Composable
fun MoreTab(vm: MainViewModel, settings: ServerSettings, player: PlayerConnection) {
    val context = LocalContext.current
    if (!settings.hasServer) {
        Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(24.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            Text("Offline mode", style = MaterialTheme.typography.titleMedium)
            Text("Playing the music stored on this phone. Nothing is sent anywhere.")
            vm.stats?.let { Text("${it.tracks} tracks found on this phone") }
            Group("Tools") {
                OutlinedButton(onClick = { vm.tool = Tool.Downloads }, Modifier.fillMaxWidth()) { Text("⬇ Download music") }
            }
            Group("Sound") {
                OutlinedButton(onClick = { vm.tool = Tool.Sound }, Modifier.fillMaxWidth()) { Text("🎚 Equalizer & sound") }
                VolumeLeveling()
            }
            Group("Music folders on this phone", collapsed = false) { PhoneFolders(vm) }
            Group("Sleep & alarm", collapsed = true) { SleepAlarm(vm) }
            Group("Appearance & language", collapsed = true) { AppearanceSettings() }
            Button(onClick = { vm.disconnect() }, Modifier.fillMaxWidth()) { Text("Connect to a NoTrackTunes server") }
            Text("With a server you also get playlists, syncing, remote control between devices and tagging.",
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        return
    }
    val downloaded by vm.downloads.ids.collectAsState()
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Group("Server") {
            Text(settings.baseUrl, style = MaterialTheme.typography.bodyLarge)
            vm.stats?.let { Text("${it.tracks} tracks · ${it.artists} artists · ${it.albums} albums", style = MaterialTheme.typography.bodySmall) }
            Button(onClick = { vm.tool = Tool.ServerFeatures }, Modifier.fillMaxWidth()) { Text("Turn features on or off") }
            OutlinedButton(onClick = { vm.tool = Tool.Web("settings", "Server settings") }, Modifier.fillMaxWidth()) { Text("All server settings") }
            OutlinedButton(onClick = { vm.tool = Tool.Web("", "Web interface") }, Modifier.fillMaxWidth()) { Text("Open full web interface") }
            OutlinedButton(onClick = { vm.refreshAll() }, Modifier.fillMaxWidth()) { Text("Refresh library") }
        }
        Group("Tools") {
            val f = vm.serverFeatures
            val tp = remember { context.getSharedPreferences("ui", android.content.Context.MODE_PRIVATE) }
            var hidden by remember { mutableStateOf(tp.getStringSet("hidden_tools", emptySet())!!.toSet()) }
            var choosing by remember { mutableStateOf(false) }
            val all = listOf(
                Triple("insights", "📊 Insights & statistics") { vm.tool = Tool.Insights },
                Triple("downloads", "⬇ Download music") { vm.tool = Tool.Downloads },
                Triple("import", "Import a playlist (Spotify CSV, M3U, YouTube…)") { vm.tool = Tool.Import },
                Triple("smart", "✨ New smart playlist") { vm.tool = Tool.SmartEdit(null) },
                Triple("duplicates", "Find duplicates") { vm.tool = Tool.Duplicates },
                Triple("taghistory", "Tag history (undo)") { vm.tool = Tool.TagHistory },
                Triple("cleanup", "🧹 Library cleanup") { vm.tool = Tool.Web("cleanup", "Library cleanup") },
                Triple("changes", "Bulk changes & undo") { vm.tool = Tool.Web("changes", "Bulk changes & undo") },
                Triple("trash", "Duplicate trash") { vm.tool = Tool.Web("trash", "Duplicate trash") },
                Triple("recs", "For you (ListenBrainz)") { vm.tool = Tool.Web("recs", "For you") },
                Triple("sync", "Sync status") { vm.tool = Tool.Web("sync", "Sync status") },
            ).filter { (k, _, _) ->
                when (k) { "taghistory" -> f["tagging"] == true; "recs" -> f["recommendations"] == true; "sync" -> f["sync"] == true; else -> true }
            }
            if (choosing) {
                Text("Shown in Tools:", style = MaterialTheme.typography.bodySmall)
                all.forEach { (k, label, _) ->
                    Row(Modifier.fillMaxWidth().clickable {
                        hidden = if (k in hidden) hidden - k else hidden + k; tp.edit().putStringSet("hidden_tools", hidden).apply()
                    }, verticalAlignment = Alignment.CenterVertically) {
                        androidx.compose.material3.Checkbox(k !in hidden, null); Text(label)
                    }
                }
                TextButton(onClick = { choosing = false }) { Text("Done") }
            } else {
                all.filter { it.first !in hidden }.forEach { (_, label, go) ->
                    OutlinedButton(onClick = go, Modifier.fillMaxWidth()) { Text(label) }
                }
                TextButton(onClick = { choosing = true }) { Text("Choose tools…") }
            }
            Text(if (f["tagging"] == true) "Edit a song's tags: long-press it → Metadata."
                 else "Tag editing: turn on Tagging (Turn features on or off, above), then long-press a song → Metadata.",
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        Group("Music on this phone") {
            Text("${downloaded.size} songs downloaded. They play even when the server is off (saved in Music/NoTrackTunes). " +
                "Download single albums or playlists with ⬇.",
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            OutlinedButton(onClick = { vm.downloadAll() }, Modifier.fillMaxWidth()) { Text("Download whole library") }
            if (downloaded.isNotEmpty()) TextButton(onClick = { vm.removeDownloads() }) { Text("Remove downloaded songs from this phone") }
        }
        Group("Sound") {
            OutlinedButton(onClick = { vm.tool = Tool.Sound }, Modifier.fillMaxWidth()) { Text("🎚 Equalizer & sound") }
            VolumeLeveling()
        }
        Group("Music folders on this phone", collapsed = true) { PhoneFolders(vm) }
        Group("Sleep & alarm", collapsed = true) { SleepAlarm(vm) }
        Group("Appearance & language", collapsed = true) { AppearanceSettings() }
        Group("Advanced", collapsed = true) {
            if (settings.baseUrl.startsWith("http://")) Text(
                "⚠ Unencrypted http. That's fine over WireGuard, Tailscale or your own Wi-Fi, because the VPN or network protects it. " +
                    "If you ever reach this server another way, switch to https.",
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.tertiary)
            StayReachable()
            PhoneSync(vm)
            TextButton(onClick = { vm.disconnect() }) { Text("Disconnect from this server") }
        }
    }
}

/** The server's web interface (or one [view] of it), signed in as this phone. */
@SuppressLint("SetJavaScriptEnabled")
@Composable
fun ServerWebPage(vm: MainViewModel, settings: ServerSettings, player: PlayerConnection, view: String, modifier: Modifier) {
    val context = LocalContext.current
    val base = Uri.parse(settings.baseUrl)
    AndroidView(modifier = modifier, factory = { ctx ->
        settings.token?.let { tok ->
            val secure = if (base.scheme == "https") "; Secure" else ""
            CookieManager.getInstance().setCookie(settings.baseUrl, "ntt_session=${sessionValue(tok)}; Path=/; HttpOnly$secure; SameSite=Strict")
        }
        WebView(ctx).apply {
            // Without this the page is told its window has no height and shows only a thin strip.
            layoutParams = android.view.ViewGroup.LayoutParams(android.view.ViewGroup.LayoutParams.MATCH_PARENT, android.view.ViewGroup.LayoutParams.MATCH_PARENT)
            this.settings.javaScriptEnabled = true      // the web UI needs JS
            this.settings.domStorageEnabled = true
            this.settings.allowFileAccess = false       // no access to the phone's files
            this.settings.allowContentAccess = false
            this.settings.mediaPlaybackRequiresUserGesture = true
            // Lets the page know it's inside the app: it hides its own player and hands playback to us.
            this.settings.userAgentString = this.settings.userAgentString + " NoTrackTunesApp"
            webViewClient = object : WebViewClient() {
                // The paired server's own certificate: allowed only if its key matches the pin.
                override fun onReceivedSslError(view: WebView, handler: android.webkit.SslErrorHandler, error: android.net.http.SslError) {
                    val pin = vm.pin
                    val cert = if (Build.VERSION.SDK_INT >= 29) error.certificate.x509Certificate else null
                    val host = runCatching { android.net.Uri.parse(error.url).host }.getOrNull()
                    if (pin != null && cert != null && host == base.host && app.notracktunes.data.Pinning.spki(cert) == pin) handler.proceed()
                    else handler.cancel()
                }
                // Stay on the NoTrackTunes server; anything else opens in the normal browser.
                override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
                    val u = request.url
                    if (u.scheme == "ntt-app") {  // "play this" from the web page -> native player
                        if (u.host == "play") vm.playServerQueue(player, u.getQueryParameter("index")?.toIntOrNull() ?: 0,
                            u.getQueryParameter("position")?.toLongOrNull() ?: 0)
                        return true
                    }
                    if (u.scheme == base.scheme && u.host == base.host && u.port == base.port) return false
                    runCatching { context.startActivity(Intent(Intent.ACTION_VIEW, u)) }
                    return true
                }
            }
            loadUrl(if (view.isEmpty()) settings.baseUrl else base.buildUpon().appendQueryParameter("view", view).build().toString())
        }
    })
}
