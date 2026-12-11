package com.kinora.tv.updater

/**
 * A semantic version such as 1.4.2 or 1.5.0-beta.2. A leading v and build metadata after a plus
 * are accepted and the metadata is ignored, as semantic versioning orders them.
 */
data class AppVersion(val major: Int, val minor: Int, val patch: Int, val preRelease: List<String> = emptyList()) : Comparable<AppVersion> {
    override fun compareTo(other: AppVersion): Int {
        compareValues(major, other.major).let { if (it != 0) return it }
        compareValues(minor, other.minor).let { if (it != 0) return it }
        compareValues(patch, other.patch).let { if (it != 0) return it }
        return comparePreRelease(preRelease, other.preRelease)
    }

    override fun toString(): String = "$major.$minor.$patch" + if (preRelease.isEmpty()) "" else "-" + preRelease.joinToString(".")

    companion object {
        private val PATTERN = Regex("""^[vV]?(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$""")

        /** The version in the text, or null when it is not a semantic version. Missing minor and patch numbers count as zero. */
        fun parse(text: String?): AppVersion? {
            val match = PATTERN.matchEntire(text?.trim().orEmpty()) ?: return null
            val numbers = match.groupValues.subList(1, 4).map { if (it.isEmpty()) 0 else it.toIntOrNull() ?: return null }
            val preRelease = match.groupValues[4].takeIf { it.isNotEmpty() }?.split('.') ?: emptyList()
            if (preRelease.any { it.isEmpty() }) return null
            return AppVersion(numbers[0], numbers[1], numbers[2], preRelease)
        }

        /** True when candidate parses and is later than current. A current version that does not parse takes any parsed candidate. */
        fun isNewer(candidate: String?, current: String?): Boolean {
            val next = parse(candidate) ?: return false
            val installed = parse(current) ?: return true
            return next > installed
        }

        /**
         * Semantic versioning order for the parts after the dash. A release ranks above its
         * pre-releases, numeric parts compare as numbers and rank below text parts, and a longer
         * list wins when every shared part is equal.
         */
        private fun comparePreRelease(left: List<String>, right: List<String>): Int {
            if (left.isEmpty() && right.isEmpty()) return 0
            if (left.isEmpty()) return 1
            if (right.isEmpty()) return -1
            for (index in 0 until minOf(left.size, right.size)) {
                val a = left[index]
                val b = right[index]
                val aNumber = a.toLongOrNull()
                val bNumber = b.toLongOrNull()
                val result = when {
                    aNumber != null && bNumber != null -> aNumber.compareTo(bNumber)
                    aNumber != null -> -1
                    bNumber != null -> 1
                    else -> a.compareTo(b)
                }
                if (result != 0) return result
            }
            return left.size.compareTo(right.size)
        }
    }
}
