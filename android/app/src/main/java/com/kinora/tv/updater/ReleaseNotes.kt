package com.kinora.tv.updater

import java.util.Locale

/** Release notes and sizes as plain text for the TV screen. */
object ReleaseNotes {
    private val LINK = Regex("""\[([^\]]+)]\([^)]+\)""")
    private val EMPHASIS = Regex("""(\*\*|__|`)""")
    private val HEADING = Regex("""^#{1,6}\s+""")
    private val BULLET = Regex("""^\s*[-*+]\s+""")
    private val COMMENT = Regex("""<!--.*?-->""", RegexOption.DOT_MATCHES_ALL)

    /** The Markdown of a GitHub release body without its markup, links reduced to their text and blank runs collapsed. */
    fun plain(markdown: String?): String {
        if (markdown.isNullOrBlank()) return ""
        val lines = COMMENT.replace(markdown.replace("\r\n", "\n"), "").lines().map { line ->
            var text = LINK.replace(line) { it.groupValues[1] }
            text = EMPHASIS.replace(text, "")
            text = HEADING.replace(text, "")
            if (BULLET.containsMatchIn(text)) text = BULLET.replace(text, "• ")
            text.trimEnd()
        }
        return lines.joinToString("\n").replace(Regex("\n{3,}"), "\n\n").trim()
    }

    /** A byte count in MB with one decimal, such as 41.3 MB. */
    fun megabytes(bytes: Long): String = String.format(Locale.ROOT, "%.1f MB", bytes / BYTES_PER_MEGABYTE)

    private const val BYTES_PER_MEGABYTE = 1_000_000.0
}
