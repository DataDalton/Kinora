package com.kinora.tv.core

/**
 * Ids of the rows behind the recorded fixtures. backend/tests/integration/api/test_android_fixtures.py
 * inserts them from a fixed range, so they stay the same on every recording.
 */
object RecordedIds {
    const val BASE = 9_100_000L
    const val PROFILE = BASE + 10
    const val OTHER_PROFILE = BASE + 11
    const val KIDS_PROFILE = BASE + 12
    const val MOVIE_NEW = BASE + 40
    const val MOVIE_OLD = BASE + 41
    const val SHOW = BASE + 77
    const val EPISODE_ONE = BASE + 901
    const val EPISODE_TWO = BASE + 902
    const val EPISODE_THREE = BASE + 903
    const val ALBUM = BASE + 12
    const val TRACK_ONE = BASE + 501
    const val TRACK_TWO = BASE + 502
    const val PINNED_COLLECTION = BASE + 5
}
