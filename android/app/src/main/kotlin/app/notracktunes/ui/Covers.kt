package app.notracktunes.ui

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.util.LruCache
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Album
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.produceState
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import app.notracktunes.NttApp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.Request

/** Tiny cover loader: authenticated client, downsampled decode, memory LRU. Misses are cached too. */
object CoverCache {
    private val cache = object : LruCache<String, Any>(48 * 1024 * 1024) {
        override fun sizeOf(key: String, value: Any) = (value as? Bitmap)?.allocationByteCount ?: 64
    }
    private val NONE = Any()

    fun decode(bytes: ByteArray, maxPx: Int = 600): Bitmap? {
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeByteArray(bytes, 0, bytes.size, bounds)
        if (bounds.outWidth <= 0 || bounds.outWidth > 20000 || bounds.outHeight > 20000) return null
        var sample = 1
        while (bounds.outWidth / (sample * 2) >= maxPx && bounds.outHeight / (sample * 2) >= maxPx) sample *= 2
        return BitmapFactory.decodeByteArray(bytes, 0, bytes.size, BitmapFactory.Options().apply { inSampleSize = sample })
    }

    suspend fun load(app: NttApp, url: String): Bitmap? {
        cache.get(url)?.let { return it as? Bitmap }
        val bmp = withContext(Dispatchers.IO) {
            if (url.startsWith("content://")) return@withContext phoneArt(app, android.net.Uri.parse(url))
            runCatching {
                app.http.newCall(Request.Builder().url(url).build()).execute().use { r ->
                    if (!r.isSuccessful) null else r.body.bytes().takeIf { it.size <= 10 * 1024 * 1024 }?.let { decode(it) }
                }
            }.getOrNull()
        }
        cache.put(url, bmp ?: NONE)
        return bmp
    }
}

/** Embedded cover of a file on the phone (Android's own thumbnail, or read from the file). */
private fun phoneArt(app: NttApp, uri: android.net.Uri): Bitmap? = runCatching {
    if (android.os.Build.VERSION.SDK_INT >= 29) app.contentResolver.loadThumbnail(uri, android.util.Size(512, 512), null)
    else android.media.MediaMetadataRetriever().run {
        try { setDataSource(app, uri); embeddedPicture?.let { CoverCache.decode(it, 512) } } finally { release() }
    }
}.getOrNull()

/** Cover from a URL (server) or raw bytes (embedded in a phone file), with a placeholder. */
@Composable
fun Cover(url: String?, modifier: Modifier = Modifier, data: ByteArray? = null) {
    val app = LocalContext.current.applicationContext as NttApp
    val bmp by produceState<Bitmap?>(null, url, data) {
        value = when {
            data != null -> withContext(Dispatchers.Default) { CoverCache.decode(data) }
            url != null -> CoverCache.load(app, url)
            else -> null
        }
    }
    Box(modifier.clip(MaterialTheme.shapes.medium).background(MaterialTheme.colorScheme.primary.copy(alpha = 0.15f)),
        contentAlignment = Alignment.Center) {
        val b = bmp
        if (b != null) Image(b.asImageBitmap(), null, Modifier.fillMaxSize(), contentScale = ContentScale.Crop)
        else Icon(Icons.Filled.Album, null, Modifier.fillMaxSize(0.5f), tint = MaterialTheme.colorScheme.primary)
    }
}
