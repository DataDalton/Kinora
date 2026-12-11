package com.kinora.tv.ui.components

import java.text.DateFormatSymbols
import java.text.ParseException
import java.text.SimpleDateFormat
import java.util.Calendar
import java.util.Date
import java.util.Locale
import java.util.TimeZone

/**
 * The dates the Watch pages show, read from the server's ISO text. The app runs on Android 7,
 * which has no java.time, so days are counted as days since 1970 in UTC and moments as Dates.
 */
object WatchDates {
    private val utc: TimeZone = TimeZone.getTimeZone("UTC")
    private const val DAY_MILLIS = 86_400_000L
    private val fraction = Regex("""\.\d+""")

    /** A server timestamp such as 2026-12-06T01:48:14.432720+00:00, null when it does not parse. */
    fun instant(text: String?): Date? {
        if (text.isNullOrBlank()) return null
        val plain = fraction.replaceFirst(text, "").replace(Regex("Z$"), "+00:00")
        return try {
            SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ssXXX", Locale.ENGLISH).parse(plain)
        } catch (_: ParseException) {
            null
        }
    }

    /** A moment in the TV's time zone, such as Dec 6, 9:00 PM for the pattern MMM d, h:mm a. */
    fun formatInstant(date: Date, pattern: String): String = SimpleDateFormat(pattern, Locale.ENGLISH).format(date)

    /** A calendar day such as 2027-01-15 as days since 1970, null when it does not parse. */
    fun day(text: String?): Long? {
        val parts = text?.take(DAY_TEXT_LENGTH)?.split("-")?.mapNotNull { it.toIntOrNull() } ?: return null
        if (parts.size != 3) return null
        val calendar = Calendar.getInstance(utc).apply {
            clear()
            set(parts[0], parts[1] - 1, parts[2])
        }
        return calendar.timeInMillis / DAY_MILLIS
    }

    /** Today on the TV's calendar, as days since 1970. */
    fun today(): Long {
        val local = Calendar.getInstance()
        val calendar = Calendar.getInstance(utc).apply {
            clear()
            set(local.get(Calendar.YEAR), local.get(Calendar.MONTH), local.get(Calendar.DAY_OF_MONTH))
        }
        return calendar.timeInMillis / DAY_MILLIS
    }

    fun yearOf(day: Long): Int = Calendar.getInstance(utc).apply { timeInMillis = day * DAY_MILLIS }.get(Calendar.YEAR)

    /** A day in a pattern such as EEEE, MMMM d. */
    fun formatDay(day: Long, pattern: String): String =
        SimpleDateFormat(pattern, Locale.ENGLISH).apply { timeZone = utc }.format(Date(day * DAY_MILLIS))

    /** January for 1 through December for 12. */
    fun monthName(month: Int): String = DateFormatSymbols(Locale.ENGLISH).months[month - 1]

    /** Monday for 0 through Sunday for 6, the order the server lists weekdays in. */
    fun weekdayName(index: Int): String = DateFormatSymbols(Locale.ENGLISH).weekdays[(index + 1) % 7 + 1]

    private const val DAY_TEXT_LENGTH = 10
}
