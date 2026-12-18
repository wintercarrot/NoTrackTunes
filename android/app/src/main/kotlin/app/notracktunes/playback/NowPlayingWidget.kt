package app.notracktunes.playback

import android.app.PendingIntent
import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.view.KeyEvent
import android.widget.RemoteViews
import app.notracktunes.MainActivity
import app.notracktunes.R

/** Home-screen widget: cover, title/artist and previous / play-pause / next. Updated by the player. */
class NowPlayingWidget : AppWidgetProvider() {
    override fun onUpdate(context: Context, manager: AppWidgetManager, ids: IntArray) = render(context, last)

    data class Info(val title: String?, val artist: String?, val playing: Boolean, val cover: Bitmap?)

    companion object {
        @Volatile private var last = Info(null, null, false, null)

        fun update(context: Context, info: Info) {
            last = info
            render(context, info)
        }

        private fun button(context: Context, code: Int, key: Int): PendingIntent {
            // Media buttons go to Media3's receiver, which wakes the player service if needed.
            val i = Intent(Intent.ACTION_MEDIA_BUTTON).setClassName(context, "androidx.media3.session.MediaButtonReceiver")
                .putExtra(Intent.EXTRA_KEY_EVENT, KeyEvent(KeyEvent.ACTION_DOWN, key))
            return PendingIntent.getBroadcast(context, code, i, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        }

        private fun render(context: Context, info: Info) {
            val manager = AppWidgetManager.getInstance(context)
            val ids = manager.getAppWidgetIds(ComponentName(context, NowPlayingWidget::class.java))
            if (ids.isEmpty()) return
            val v = RemoteViews(context.packageName, R.layout.widget_now_playing)
            v.setTextViewText(R.id.widget_title, info.title ?: context.getString(R.string.app_name))
            v.setTextViewText(R.id.widget_artist, info.artist ?: context.getString(R.string.widget_idle))
            if (info.cover != null) v.setImageViewBitmap(R.id.widget_cover, info.cover)
            else v.setImageViewResource(R.id.widget_cover, R.mipmap.ic_launcher)
            v.setImageViewResource(R.id.widget_play, if (info.playing) android.R.drawable.ic_media_pause else android.R.drawable.ic_media_play)
            v.setContentDescription(R.id.widget_play, if (info.playing) "Pause" else "Play")
            v.setOnClickPendingIntent(R.id.widget_prev, button(context, 11, KeyEvent.KEYCODE_MEDIA_PREVIOUS))
            v.setOnClickPendingIntent(R.id.widget_play, button(context, 12, if (info.playing) KeyEvent.KEYCODE_MEDIA_PAUSE else KeyEvent.KEYCODE_MEDIA_PLAY))
            v.setOnClickPendingIntent(R.id.widget_next, button(context, 13, KeyEvent.KEYCODE_MEDIA_NEXT))
            val open = PendingIntent.getActivity(context, 10, Intent(context, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE)
            v.setOnClickPendingIntent(R.id.widget_cover, open)
            v.setOnClickPendingIntent(R.id.widget_title, open)
            manager.updateAppWidget(ids, v)
        }

        /** Scale covers down: widget updates go through a small binder buffer. */
        fun small(b: Bitmap?): Bitmap? = b?.let {
            val max = 200
            if (it.width <= max && it.height <= max) it
            else Bitmap.createScaledBitmap(it, max, (max * it.height / it.width.toFloat()).toInt().coerceAtLeast(1), true)
        }
    }
}
