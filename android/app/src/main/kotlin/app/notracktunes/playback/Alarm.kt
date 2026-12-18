package app.notracktunes.playback

import android.app.AlarmManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.os.Build
import java.util.Calendar

/**
 * Wake up to music: one alarm (time, what to play, every day or once). Uses Android's alarm clock
 * (shown in the status bar, exact, works in Doze) and opens [AlarmActivity] at that time.
 */
object Alarm {
    data class Config(val on: Boolean, val hour: Int, val minute: Int, val daily: Boolean,
                      /** "favourites", "shuffle", "playlist:<id>", "smart:<id>" */
                      val source: String, val sourceName: String)

    private fun prefs(c: Context) = c.getSharedPreferences("alarm", Context.MODE_PRIVATE)

    fun load(c: Context): Config = prefs(c).run {
        Config(getBoolean("on", false), getInt("hour", 7), getInt("minute", 0), getBoolean("daily", true),
            getString("source", "shuffle") ?: "shuffle", getString("source_name", "Shuffle all") ?: "Shuffle all")
    }

    fun save(c: Context, cfg: Config) {
        prefs(c).edit().putBoolean("on", cfg.on).putInt("hour", cfg.hour).putInt("minute", cfg.minute)
            .putBoolean("daily", cfg.daily).putString("source", cfg.source).putString("source_name", cfg.sourceName).apply()
        schedule(c)
    }

    fun canSchedule(c: Context): Boolean =
        Build.VERSION.SDK_INT < 31 || c.getSystemService(AlarmManager::class.java).canScheduleExactAlarms()

    fun nextTime(cfg: Config, now: Calendar = Calendar.getInstance()): Calendar =
        (now.clone() as Calendar).apply {
            set(Calendar.HOUR_OF_DAY, cfg.hour); set(Calendar.MINUTE, cfg.minute); set(Calendar.SECOND, 0); set(Calendar.MILLISECOND, 0)
            if (!after(now)) add(Calendar.DAY_OF_MONTH, 1)
        }

    // A broadcast (not an activity): Android doesn't let apps open screens from the background,
    // so the receiver starts the music and shows a full-screen alarm notification.
    private fun intent(c: Context, snooze: Boolean = false): PendingIntent =
        PendingIntent.getBroadcast(c, if (snooze) 2 else 1,
            Intent(c, AlarmReceiver::class.java).setAction(AlarmReceiver.RING),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)

    /** (Re)schedule from the saved settings; called on change, after it rang, at app start and after a reboot. */
    fun schedule(c: Context) {
        val am = c.getSystemService(AlarmManager::class.java)
        val cfg = load(c)
        am.cancel(intent(c))
        if (!cfg.on || !canSchedule(c)) return
        val show = PendingIntent.getActivity(c, 3, Intent(c, app.notracktunes.MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE)
        am.setAlarmClock(AlarmManager.AlarmClockInfo(nextTime(cfg).timeInMillis, show), intent(c))
    }

    fun snooze(c: Context, minutes: Int = 10) {
        if (!canSchedule(c)) return
        val show = PendingIntent.getActivity(c, 3, Intent(c, app.notracktunes.MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE)
        c.getSystemService(AlarmManager::class.java)
            .setAlarmClock(AlarmManager.AlarmClockInfo(System.currentTimeMillis() + minutes * 60_000L, show), intent(c, snooze = true))
    }

    /** After it rang: a one-time alarm turns itself off, a daily one is set for tomorrow. */
    fun rang(c: Context) {
        val cfg = load(c)
        if (!cfg.daily) save(c, cfg.copy(on = false)) else schedule(c)
    }
}
