package com.kinora.tv.core.storage

import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.booleanPreferencesKey
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.stringPreferencesKey
import com.kinora.tv.core.api.KinoraJson
import com.kinora.tv.core.api.ServerAddress
import com.kinora.tv.core.discovery.SavedServer
import com.kinora.tv.core.discovery.SavedServerStore
import kotlinx.coroutines.flow.first
import kotlinx.serialization.SerializationException
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import java.util.UUID

/** Settings that are not secret, kept in DataStore. Tokens live in the encrypted token store. */
class AppPreferences(private val dataStore: DataStore<Preferences>) : SavedServerStore {
    /** The server root the app talks to, or null before setup. */
    suspend fun server(): HttpUrl? = dataStore.data.first()[SERVER_KEY]?.toHttpUrlOrNull()

    /** Saves a bare address and drops the saved server record, or forgets the server when null. */
    suspend fun setServer(server: HttpUrl?) {
        dataStore.edit { preferences ->
            preferences.remove(SAVED_SERVER_KEY)
            if (server == null) {
                preferences.remove(SERVER_KEY)
            } else {
                preferences[SERVER_KEY] = ServerAddress.display(server)
            }
        }
    }

    /**
     * The saved server with its id and the addresses it can be reached at. An install from before
     * the record existed reads as a typed address without an id.
     */
    override suspend fun savedServer(): SavedServer? {
        val preferences = dataStore.data.first()
        val address = preferences[SERVER_KEY] ?: return null
        val saved = preferences[SAVED_SERVER_KEY]?.let { text ->
            try {
                KinoraJson.decodeFromString(SavedServer.serializer(), text)
            } catch (_: SerializationException) {
                null
            } catch (_: IllegalArgumentException) {
                null
            }
        }
        return if (saved != null && saved.address == address) saved else SavedServer(address = address, chosenAddress = address)
    }

    /** Saves the record and its address as the server in use. */
    override suspend fun saveServer(server: SavedServer) {
        dataStore.edit { preferences ->
            preferences[SERVER_KEY] = server.address
            preferences[SAVED_SERVER_KEY] = KinoraJson.encodeToString(SavedServer.serializer(), server)
        }
    }

    /** Whether the start screen has already asked for the local network permission. */
    suspend fun localNetworkAsked(): Boolean = dataStore.data.first()[LOCAL_NETWORK_ASKED_KEY] == true

    suspend fun setLocalNetworkAsked() {
        dataStore.edit { preferences -> preferences[LOCAL_NETWORK_ASKED_KEY] = true }
    }

    /** A random id made once per install, used to name this TV to the server's remote control. */
    suspend fun deviceId(): String {
        dataStore.data.first()[DEVICE_ID_KEY]?.let { return it }
        var created = ""
        dataStore.edit { preferences ->
            created = preferences[DEVICE_ID_KEY] ?: "tv-${UUID.randomUUID()}"
            preferences[DEVICE_ID_KEY] = created
        }
        return created
    }

    companion object {
        private val SERVER_KEY = stringPreferencesKey("server")
        private val SAVED_SERVER_KEY = stringPreferencesKey("savedServer")
        private val LOCAL_NETWORK_ASKED_KEY = booleanPreferencesKey("localNetworkAsked")
        private val DEVICE_ID_KEY = stringPreferencesKey("deviceId")
    }
}
