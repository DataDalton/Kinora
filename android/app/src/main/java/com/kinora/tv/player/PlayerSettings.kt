package com.kinora.tv.player

import android.content.Context
import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.booleanPreferencesKey
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import com.kinora.tv.core.playback.FrameRateMatching
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.map

private val Context.playerDataStore: DataStore<Preferences> by preferencesDataStore(name = "player")

/** Player settings kept on this TV. */
class PlayerSettings(context: Context) {
    private val store = context.applicationContext.playerDataStore

    val frameRateMatching: Flow<FrameRateMatching> = store.data.map { FrameRateMatching.fromKey(it[FRAME_RATE_KEY]) }

    suspend fun frameRateMatchingNow(): FrameRateMatching = frameRateMatching.first()

    suspend fun setFrameRateMatching(value: FrameRateMatching) {
        store.edit { it[FRAME_RATE_KEY] = value.key }
    }

    /** Whether the stats overlay was left open, so it shows again in the next player. */
    val statsOverlay: Flow<Boolean> = store.data.map { it[STATS_KEY] == true }

    suspend fun setStatsOverlay(open: Boolean) {
        store.edit { it[STATS_KEY] = open }
    }

    companion object {
        private val FRAME_RATE_KEY = stringPreferencesKey("frameRateMatching")
        private val STATS_KEY = booleanPreferencesKey("statsOverlay")
    }
}
