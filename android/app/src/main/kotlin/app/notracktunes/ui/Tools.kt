package app.notracktunes.ui

import android.net.Uri
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.material3.Button
import androidx.compose.material3.Checkbox
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import app.notracktunes.data.ApiException
import app.notracktunes.data.Track
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.put

/** Full-screen tools that used to live only in the web interface. */
sealed interface Tool {
    data object Downloads : Tool
    data object Import : Tool
    data object Duplicates : Tool
    data class Tags(val track: Track) : Tool
    data class SmartEdit(val id: Int?) : Tool
}

// ---- tiny JSON helpers (tool screens talk to the API untyped) ----
private fun JsonElement?.o(): JsonObject? = this as? JsonObject
private fun JsonElement?.a(): List<JsonElement> = (this as? JsonArray) ?: emptyList()
private fun JsonObject?.s(k: String): String? = (this?.get(k) as? JsonPrimitive)?.takeIf { it !is JsonNull }?.contentOrNull
private fun JsonObject?.i(k: String): Int? = (this?.get(k) as? JsonPrimitive)?.intOrNull
private fun JsonObject?.d(k: String): Double? = (this?.get(k) as? JsonPrimitive)?.doubleOrNull
private fun JsonObject?.b(k: String): Boolean? = (this?.get(k) as? JsonPrimitive)?.booleanOrNull

@Composable
fun ToolScreen(vm: MainViewModel, tool: Tool, onClose: () -> Unit) {
    BackHandler { onClose() }
    Surface(Modifier.fillMaxSize()) {
        when (tool) {
            Tool.Downloads -> DownloadsScreen(vm, onClose)
            Tool.Import -> ImportScreen(vm, onClose)
            Tool.Duplicates -> DuplicatesScreen(vm, onClose)
            is Tool.Tags -> TagScreen(vm, tool.track, onClose)
            is Tool.SmartEdit -> SmartEditScreen(vm, tool.id, onClose)
        }
    }
}

@Composable
private fun Hint(text: String) = Text(text, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)

@Composable
private fun ErrorText(text: String?) { if (text != null) Text(text, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }

// ---------------------------------------------------------------- downloads

@Composable
private fun DownloadsScreen(vm: MainViewModel, onClose: () -> Unit) {
    val scope = rememberCoroutineScope()
    var providers by remember { mutableStateOf<List<JsonObject>>(emptyList()) }
    var provider by remember { mutableStateOf<String?>(null) }
    var q by remember { mutableStateOf("") }
    var results by remember { mutableStateOf<List<JsonObject>>(emptyList()) }
    var jobs by remember { mutableStateOf<List<JsonObject>>(emptyList()) }
    var busy by remember { mutableStateOf(false) }
    var err by remember { mutableStateOf<String?>(null) }
    var dup by remember { mutableStateOf<Pair<JsonObject, String>?>(null) }
    LaunchedEffect(Unit) {
        try {
            providers = vm.raw("GET", "api/downloads/providers").a().mapNotNull { it.o() }
            provider = providers.firstOrNull { it.b("available") == true }?.s("name") ?: providers.firstOrNull()?.s("name")
        } catch (e: ApiException) { err = e.message }
        while (true) {
            try { jobs = vm.raw("GET", "api/downloads").a().mapNotNull { it.o() } } catch (_: ApiException) {}
            delay(2000)
        }
    }
    fun submit(r: JsonObject, force: Boolean) = scope.launch {
        try {
            vm.raw("POST", "api/downloads", JsonObject(r + ("force" to JsonPrimitive(force)))); err = null; dup = null
        } catch (e: ApiException) {
            if (e.code == 409) dup = r to (e.message ?: "Already in your library") else err = e.message
        }
    }
    fun search() = scope.launch {
        val p = provider ?: return@launch
        busy = true; err = null
        try { results = vm.raw("GET", "api/downloads/search", query = mapOf("provider" to p, "q" to q)).a().mapNotNull { it.o() } }
        catch (e: ApiException) { err = e.message } finally { busy = false }
    }
    Column(Modifier.fillMaxSize()) {
        BackTitle("Download music", onBack = onClose)
        LazyColumn(Modifier.fillMaxSize().padding(horizontal = 16.dp)) {
            item {
                if (providers.size > 1) Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    providers.forEach { p ->
                        FilterChip(selected = provider == p.s("name"), onClick = { provider = p.s("name") },
                            label = { Text(p.s("label") ?: p.s("name") ?: "?") }, enabled = p.b("available") != false)
                    }
                }
                OutlinedTextField(q, { q = it }, singleLine = true, placeholder = { Text("Artist and song, e.g. Radiohead Airbag") },
                    modifier = Modifier.fillMaxWidth().padding(vertical = 8.dp))
                Button(onClick = { search() }, enabled = q.isNotBlank() && !busy && provider != null, modifier = Modifier.fillMaxWidth()) { Text("Search") }
                Hint("Downloads go to your server's music folder and appear in the library when done. " +
                    if (provider == "slskd") "Soulseek is peer-to-peer: other users see your Soulseek name and IP." else "Searches are sent to YouTube.")
                if (busy) LinearProgressIndicator(Modifier.fillMaxWidth().padding(top = 8.dp))
                ErrorText(err)
                dup?.let { (r, msg) ->
                    Text(msg, Modifier.padding(top = 8.dp), style = MaterialTheme.typography.bodySmall)
                    Row { TextButton(onClick = { submit(r, true) }) { Text("Download anyway") }; TextButton(onClick = { dup = null }) { Text("Skip") } }
                }
            }
            items(results) { r ->
                Row(Modifier.fillMaxWidth().padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(r.s("title") ?: "?", maxLines = 2, overflow = TextOverflow.Ellipsis)
                        Hint(listOfNotNull(r.s("artist"), r.d("duration")?.let { fmtSec(it) }).joinToString(" · "))
                    }
                    TextButton(onClick = { submit(r, false) }) { Text("⬇") }
                }
                HorizontalDivider()
            }
            if (jobs.isNotEmpty()) item {
                Row(Modifier.fillMaxWidth().padding(top = 20.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text("Downloads", style = MaterialTheme.typography.titleSmall, modifier = Modifier.weight(1f))
                    TextButton(onClick = { scope.launch { runCatching { vm.raw("POST", "api/downloads/clear") } } }) { Text("Clear finished") }
                }
            }
            items(jobs, key = { it.i("id") ?: 0 }) { j ->
                val st = j.s("status") ?: ""
                Column(Modifier.fillMaxWidth().padding(vertical = 6.dp)) {
                    Text(j["result"].o().s("title") ?: "?", maxLines = 1, overflow = TextOverflow.Ellipsis)
                    Hint(when (st) { "done" -> "✓ In your library"; "failed" -> "✗ " + (j.s("error") ?: "failed"); "running" -> "Downloading…"
                                     "queued" -> "Waiting…"; else -> st })
                }
            }
        }
    }
}

// ---------------------------------------------------------------- tag editing

private val TAG_LABELS = linkedMapOf("title" to "Title", "artist" to "Artist", "album" to "Album", "albumartist" to "Album artist",
    "genre" to "Genre", "date" to "Date", "tracknumber" to "Track #", "discnumber" to "Disc #")

@Composable
private fun TagScreen(vm: MainViewModel, track: Track, onClose: () -> Unit) {
    val scope = rememberCoroutineScope()
    var current by remember { mutableStateOf<JsonObject?>(null) }
    val edits = remember { mutableStateMapOf<String, String>() }
    var cands by remember { mutableStateOf<List<JsonObject>>(emptyList()) }
    var picked by remember { mutableStateOf<Int?>(null) }
    val ticked = remember { mutableStateMapOf<String, Boolean>() }
    var busy by remember { mutableStateOf(false) }
    var err by remember { mutableStateOf<String?>(null) }
    var note by remember { mutableStateOf<String?>(null) }
    suspend fun load() {
        current = vm.raw("GET", "api/tagging/tracks/${track.id}").o()
        edits.clear(); current?.get("tags").o()?.forEach { (k, v) -> (v as? JsonPrimitive)?.contentOrNull?.let { edits[k] = it } }
    }
    LaunchedEffect(track.id) { try { load() } catch (e: ApiException) { err = e.message } }
    val writable = current?.get("writable").a().mapNotNull { (it as? JsonPrimitive)?.contentOrNull }.toSet()
    val tags = current?.get("tags").o()
    fun apply(values: Map<String, String?>, source: String) = scope.launch {
        busy = true; err = null
        try {
            val r = vm.raw("POST", "api/tagging/tracks/${track.id}/apply", buildJsonObject {
                put("source", source)
                put("values", JsonObject(values.mapValues { (_, v) -> if (v.isNullOrBlank()) JsonNull else JsonPrimitive(v) }))
            }).o()
            val n = r?.get("changed").o()?.size ?: 0
            note = if (n == 0) "Nothing changed." else "Saved $n field(s). Undo anytime in the web interface → Tools → Tag history."
            cands = emptyList(); picked = null; load(); vm.refreshAll()
        } catch (e: ApiException) { err = e.message } finally { busy = false }
    }
    Column(Modifier.fillMaxSize()) {
        BackTitle("Edit tags", onBack = onClose)
        LazyColumn(Modifier.fillMaxSize().padding(horizontal = 16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            item {
                Text(track.title ?: "?", style = MaterialTheme.typography.titleMedium)
                Hint("Changes are written into the file on your server. The old values are saved first, so every change can be undone.")
                ErrorText(err); note?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.primary) }
            }
            if (current != null) item {
                Text("Look up on MusicBrainz", style = MaterialTheme.typography.titleSmall)
                OutlinedButton(enabled = !busy, modifier = Modifier.fillMaxWidth(), onClick = {
                    scope.launch {
                        busy = true; err = null
                        try {
                            cands = vm.raw("POST", "api/tagging/tracks/${track.id}/lookup", buildJsonObject {}).o()?.get("candidates").a().mapNotNull { it.o() }
                            if (cands.isEmpty()) err = "No matches on MusicBrainz."
                            picked = null
                        } catch (e: ApiException) { err = e.message } finally { busy = false }
                    }
                }) { Text("Search MusicBrainz (incl. genre)") }
                if (busy) LinearProgressIndicator(Modifier.fillMaxWidth())
            }
            itemsIndexed(cands) { i, c ->
                val changes = c["changes"].o() ?: JsonObject(emptyMap())
                Column(Modifier.fillMaxWidth().clickable {
                    picked = i; ticked.clear()
                    changes.forEach { (k, v) -> ticked[k] = (v.a().firstOrNull() as? JsonPrimitive)?.contentOrNull == null }  // fill empty fields; replacing needs a tick
                }.padding(vertical = 6.dp)) {
                    Text(c.s("label") ?: "no release", fontWeight = if (picked == i) FontWeight.Bold else FontWeight.Normal)
                    Hint("match ${c.i("score") ?: "?"}% · ${changes.size} change(s)")
                    if (picked == i) {
                        if (changes.isEmpty()) Hint("Your tags already match.")
                        changes.forEach { (k, v) ->
                            val (old, new) = v.a().map { (it as? JsonPrimitive)?.contentOrNull }.let { it.getOrNull(0) to it.getOrNull(1) }
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Checkbox(ticked[k] == true, { ticked[k] = it })
                                Column {
                                    Text("${TAG_LABELS[k] ?: k}: ${new ?: "—"}", style = MaterialTheme.typography.bodyMedium)
                                    if (old != null) Hint("now: $old")
                                }
                            }
                        }
                        val sel = changes.keys.filter { ticked[it] == true }
                        if (sel.isNotEmpty()) Button(enabled = !busy, onClick = {
                            apply(sel.associateWith { c["tags"].o().s(it) }, "musicbrainz")
                        }) { Text("Apply ${sel.size} change(s)") }
                    }
                }
                HorizontalDivider()
            }
            if (current != null) item {
                Spacer(Modifier.height(12.dp))
                Text("Edit by hand", style = MaterialTheme.typography.titleSmall)
            }
            if (current != null) items(TAG_LABELS.keys.filter { it in writable }.toList()) { k ->
                OutlinedTextField(edits[k] ?: "", { edits[k] = it }, label = { Text(TAG_LABELS[k] ?: k) }, singleLine = true, modifier = Modifier.fillMaxWidth())
            }
            if (current != null) item {
                val changed = TAG_LABELS.keys.filter { it in writable && (edits[it] ?: "") != (tags.s(it) ?: "") }
                Button(enabled = changed.isNotEmpty() && !busy, modifier = Modifier.fillMaxWidth().padding(vertical = 12.dp),
                    onClick = { apply(changed.associateWith { edits[it] }, "manual") }) { Text(if (changed.isEmpty()) "No changes" else "Save ${changed.size} change(s)") }
            }
        }
    }
}

// ---------------------------------------------------------------- duplicates

@Composable
private fun DuplicatesScreen(vm: MainViewModel, onClose: () -> Unit) {
    val scope = rememberCoroutineScope()
    var groups by remember { mutableStateOf<List<JsonObject>?>(null) }
    var err by remember { mutableStateOf<String?>(null) }
    var note by remember { mutableStateOf<String?>(null) }
    suspend fun load() { groups = vm.raw("GET", "api/duplicates").a().mapNotNull { it.o() } }
    LaunchedEffect(Unit) { try { load() } catch (e: ApiException) { err = e.message } }
    fun act(path: String, ids: List<Int>, done: String) = scope.launch {
        try {
            vm.raw("POST", path, buildJsonObject { put("ids", buildJsonArray { ids.forEach { add(JsonPrimitive(it)) } }) })
            note = done; load(); vm.refreshAll()
        } catch (e: ApiException) { err = e.message }
    }
    Column(Modifier.fillMaxSize()) {
        BackTitle("Duplicates", onBack = onClose)
        LazyColumn(Modifier.fillMaxSize().padding(horizontal = 16.dp)) {
            item {
                Hint("Same song more than once (by MusicBrainz id, or artist + title + length). The best copy is marked ★. " +
                    "“Trash the others” moves them into a trash folder on the server — restorable from the web interface until you empty it.")
                ErrorText(err); note?.let { Text(it, color = MaterialTheme.colorScheme.primary, style = MaterialTheme.typography.bodySmall) }
                if (groups == null && err == null) LinearProgressIndicator(Modifier.fillMaxWidth().padding(top = 8.dp))
                if (groups?.isEmpty() == true) Text("No duplicates found. 🎉", Modifier.padding(vertical = 24.dp))
            }
            items(groups ?: emptyList()) { g ->
                val keep = g.i("keep")
                val tracks = g["tracks"].a().mapNotNull { it.o() }
                Column(Modifier.fillMaxWidth().padding(vertical = 10.dp)) {
                    tracks.forEach { t ->
                        Text((if (t.i("id") == keep) "★ " else "   ") + "${t.s("artist") ?: "?"} – ${t.s("title") ?: "?"}",
                            maxLines = 1, overflow = TextOverflow.Ellipsis, fontWeight = if (t.i("id") == keep) FontWeight.Bold else FontWeight.Normal)
                        Hint(listOfNotNull(t.s("format")?.uppercase(), t.i("bitrate")?.let { "${it / 1000} kbps" }, t.s("path")?.substringAfterLast('/')).joinToString(" · "))
                    }
                    Row {
                        TextButton(onClick = { act("api/trash", tracks.mapNotNull { it.i("id") }.filter { it != keep }, "Moved to trash.") }) { Text("Trash the others") }
                        TextButton(onClick = { act("api/duplicates/ignore", tracks.mapNotNull { it.i("id") }, "Won't show these again.") }) { Text("Not duplicates") }
                    }
                }
                HorizontalDivider()
            }
        }
    }
}

// ---------------------------------------------------------------- playlist import

@Composable
private fun ImportScreen(vm: MainViewModel, onClose: () -> Unit) {
    val scope = rememberCoroutineScope()
    val context = LocalContext.current
    var preview by remember { mutableStateOf<JsonObject?>(null) }
    var name by remember { mutableStateOf("") }
    var link by remember { mutableStateOf("") }
    var download by remember { mutableStateOf(false) }
    var busy by remember { mutableStateOf(false) }
    var err by remember { mutableStateOf<String?>(null) }
    val downloads = vm.serverFeatures["downloads"] == true
    fun read(body: JsonObject) = scope.launch {
        busy = true; err = null
        try { preview = vm.raw("POST", "api/playlists/import/preview", body).o(); name = preview.s("name") ?: "Imported" }
        catch (e: ApiException) { err = e.message } finally { busy = false }
    }
    val pick = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri: Uri? ->
        if (uri == null) return@rememberLauncherForActivityResult
        scope.launch {
            val (fname, text) = withContext(Dispatchers.IO) {
                val n = context.contentResolver.query(uri, arrayOf(android.provider.OpenableColumns.DISPLAY_NAME), null, null, null)?.use { c ->
                    if (c.moveToFirst()) c.getString(0) else null } ?: "playlist.txt"
                val bytes = context.contentResolver.openInputStream(uri)?.use { it.readNBytes(5 * 1024 * 1024 + 1) } ?: ByteArray(0)
                n to bytes
            }
            if (text.size > 5 * 1024 * 1024) { err = "File too large (max 5 MB)"; return@launch }
            read(buildJsonObject { put("filename", fname); put("content", text.toString(Charsets.UTF_8)) })
        }
    }
    Column(Modifier.fillMaxSize()) {
        BackTitle("Import playlist", onBack = onClose)
        LazyColumn(Modifier.fillMaxSize().padding(horizontal = 16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            item {
                Hint("CSV (Spotify via exportify.net, TuneMyMusic, Soundiiz, Apple Music or Deezer exports), M3U/M3U8, XSPF, or a text file with “Artist - Title” per line.")
                Button(onClick = { pick.launch(arrayOf("*/*")) }, enabled = !busy, modifier = Modifier.fillMaxWidth()) { Text("Choose a file") }
                if (downloads) {
                    OutlinedTextField(link, { link = it }, singleLine = true, placeholder = { Text("or a YouTube / YouTube Music playlist link") },
                        modifier = Modifier.fillMaxWidth())
                    OutlinedButton(onClick = { read(buildJsonObject { put("url", link.trim()) }) }, enabled = link.isNotBlank() && !busy,
                        modifier = Modifier.fillMaxWidth()) { Text("Read link") }
                }
                if (busy) LinearProgressIndicator(Modifier.fillMaxWidth())
                ErrorText(err)
            }
            preview?.let { pv ->
                val items = pv["items"].a().mapNotNull { it.o() }
                val missing = pv.i("missing") ?: 0
                item {
                    Text("${pv.i("found") ?: 0} of ${items.size} songs found in your library", fontWeight = FontWeight.Bold)
                    OutlinedTextField(name, { name = it }, label = { Text("Playlist name") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                    if (missing > 0 && downloads) Row(verticalAlignment = Alignment.CenterVertically) {
                        Checkbox(download, { download = it }); Text("Download the $missing missing songs; they're added when done")
                    }
                    Button(enabled = !busy && name.isNotBlank(), modifier = Modifier.fillMaxWidth(), onClick = {
                        scope.launch {
                            busy = true
                            try {
                                vm.raw("POST", "api/playlists/import", buildJsonObject {
                                    put("name", name.trim()); put("download_missing", download); put("items", JsonArray(items))
                                })
                                vm.reloadLists(); onClose()
                            } catch (e: ApiException) { err = e.message } finally { busy = false }
                        }
                    }) { Text("Create playlist") }
                }
                items(items) { it2 ->
                    val ok = it2.i("track_id") != null
                    Text((if (ok) "✓ " else "✗ ") + listOfNotNull(it2.s("artist"), it2.s("title")).joinToString(" – "),
                        color = if (ok) MaterialTheme.colorScheme.onSurface else MaterialTheme.colorScheme.onSurfaceVariant,
                        style = MaterialTheme.typography.bodySmall, maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
            }
        }
    }
}

// ---------------------------------------------------------------- smart playlist editor

private val SMART_FIELDS = linkedMapOf("artist" to "Artist", "album" to "Album", "title" to "Title", "genre" to "Genre", "format" to "Format",
    "year" to "Year", "duration" to "Length (s)", "plays" to "Plays", "added_days" to "Added (days)", "played_days" to "Last played (days)")
private fun kindOf(f: String) = when (f) { "year", "duration", "plays" -> "number"; "added_days", "played_days" -> "age"; else -> "text" }
private val SMART_OPS = mapOf(
    "text" to linkedMapOf("is" to "is", "is_not" to "is not", "contains" to "contains", "not_contains" to "doesn't contain"),
    "number" to linkedMapOf("eq" to "=", "gte" to "≥", "lte" to "≤", "between" to "between"),
    "age" to linkedMapOf("within" to "within the last", "older" to "more than … ago", "never" to "never"))
private val SMART_SORTS = linkedMapOf("artist" to "Artist", "title" to "Title", "year" to "Year (newest)", "random" to "Random",
    "most_played" to "Most played", "least_played" to "Least played", "recently_added" to "Recently added", "recently_played" to "Recently played")

private class RuleState(field: String = "genre", op: String = "is", value: String = "", value2: String = "") {
    var field by mutableStateOf(field); var op by mutableStateOf(op); var value by mutableStateOf(value); var value2 by mutableStateOf(value2)
}

@Composable
private fun <T> Picker(label: String, options: Map<T, String>, onPick: (T) -> Unit) {
    var open by remember { mutableStateOf(false) }
    Column {
        OutlinedButton(onClick = { open = true }) { Text(label, maxLines = 1) }
        DropdownMenu(open, { open = false }) {
            options.forEach { (k, v) -> DropdownMenuItem({ Text(v) }, { open = false; onPick(k) }) }
        }
    }
}

@Composable
private fun SmartEditScreen(vm: MainViewModel, id: Int?, onClose: () -> Unit) {
    val scope = rememberCoroutineScope()
    var name by remember { mutableStateOf("") }
    var match by remember { mutableStateOf("all") }
    var sort by remember { mutableStateOf("artist") }
    var limit by remember { mutableStateOf("") }
    val rules = remember { mutableStateListOf(RuleState()) }
    var count by remember { mutableStateOf<Int?>(null) }
    var err by remember { mutableStateOf<String?>(null) }
    var loaded by remember { mutableStateOf(id == null) }
    LaunchedEffect(id) {
        if (id == null) return@LaunchedEffect
        try {
            val sp = vm.raw("GET", "api/smart/$id").o()
            name = sp.s("name") ?: ""
            val r = sp?.get("rules").o()
            match = r.s("match") ?: "all"; sort = r.s("sort") ?: "artist"; limit = r.i("limit")?.toString() ?: ""
            rules.clear(); r?.get("rules").a().mapNotNull { it.o() }.forEach {
                rules.add(RuleState(it.s("field") ?: "genre", it.s("op") ?: "is", it.s("value") ?: "", it.s("value2") ?: ""))
            }
        } catch (e: ApiException) { err = e.message }
        loaded = true
    }
    fun rulesJson() = buildJsonObject {
        put("match", match); put("sort", sort); limit.toIntOrNull()?.let { put("limit", it) } ?: put("limit", JsonNull)
        put("rules", JsonArray(rules.map { r ->
            buildJsonObject {
                put("field", r.field); put("op", r.op)
                val k = kindOf(r.field)
                if (r.op != "never") { if (k == "text") put("value", r.value) else r.value.toDoubleOrNull()?.let { put("value", it) } }
                if (r.op == "between") r.value2.toDoubleOrNull()?.let { put("value2", it) }
            }
        }))
    }
    val sig = rules.joinToString { "${it.field}${it.op}${it.value}${it.value2}" } + match + sort + limit
    LaunchedEffect(sig, loaded) {
        if (!loaded) return@LaunchedEffect
        delay(400)
        count = try { vm.raw("POST", "api/smart/preview", rulesJson()).o().i("count") } catch (e: ApiException) { null }
    }
    Column(Modifier.fillMaxSize()) {
        BackTitle(if (id == null) "New smart playlist" else "Edit smart playlist", onBack = onClose)
        LazyColumn(Modifier.fillMaxSize().padding(horizontal = 16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            item {
                OutlinedTextField(name, { name = it }, label = { Text("Name") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("Songs matching "); Picker(if (match == "all") "all rules" else "any rule", linkedMapOf("all" to "all rules", "any" to "any rule")) { match = it }
                }
            }
            itemsIndexed(rules) { i, r ->
                val k = kindOf(r.field)
                Surface(tonalElevation = 1.dp, shape = MaterialTheme.shapes.small, modifier = Modifier.fillMaxWidth()) {
                    Column(Modifier.padding(8.dp)) {
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            Picker(SMART_FIELDS[r.field] ?: r.field, SMART_FIELDS) { f ->
                                if (kindOf(f) != kindOf(r.field)) { r.op = SMART_OPS.getValue(kindOf(f)).keys.first(); r.value = "" }
                                r.field = f
                            }
                            Picker(SMART_OPS.getValue(k)[r.op] ?: r.op, SMART_OPS.getValue(k)) { r.op = it }
                            Spacer(Modifier.weight(1f))
                            if (rules.size > 1) TextButton(onClick = { rules.removeAt(i) }) { Text("✕") }
                        }
                        if (r.op != "never") Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            OutlinedTextField(r.value, { r.value = it }, singleLine = true, modifier = Modifier.weight(1f),
                                placeholder = { Text(if (k == "age") "days" else if (k == "number") "number" else "text") })
                            if (r.op == "between") OutlinedTextField(r.value2, { r.value2 = it }, singleLine = true, modifier = Modifier.weight(1f), placeholder = { Text("and") })
                        }
                    }
                }
            }
            item {
                if (rules.size < 20) TextButton(onClick = { rules.add(RuleState()) }) { Text("+ Add rule") }
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text("Sort by"); Picker(SMART_SORTS[sort] ?: sort, SMART_SORTS) { sort = it }
                }
                OutlinedTextField(limit, { limit = it.filter(Char::isDigit).take(4) }, label = { Text("At most … songs (optional)") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                Text(count?.let { "$it songs match right now" } ?: "…", style = MaterialTheme.typography.bodyMedium)
                ErrorText(err)
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.padding(vertical = 12.dp)) {
                    Button(enabled = name.isNotBlank(), onClick = {
                        scope.launch {
                            try {
                                val body = buildJsonObject { put("name", name.trim()); put("rules", rulesJson()) }
                                if (id == null) vm.raw("POST", "api/smart", body) else vm.raw("PUT", "api/smart/$id", body)
                                vm.reloadLists(); if (id != null) vm.openSmart(id); onClose()
                            } catch (e: ApiException) { err = e.message }
                        }
                    }) { Text("Save") }
                    if (id != null) OutlinedButton(onClick = {
                        scope.launch {
                            try { vm.raw("DELETE", "api/smart/$id"); vm.reloadLists(); onClose() } catch (e: ApiException) { err = e.message }
                        }
                    }) { Text("Delete") }
                }
            }
        }
    }
}
