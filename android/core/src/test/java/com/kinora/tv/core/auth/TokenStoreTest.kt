package com.kinora.tv.core.auth

import androidx.datastore.preferences.core.PreferenceDataStoreFactory
import com.kinora.tv.core.model.TokenPair
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Test
import java.io.File
import java.nio.file.Files
import java.security.GeneralSecurityException

class TokenStoreTest {
    private val folder: File = Files.createTempDirectory("tokens").toFile()
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val dataStore = PreferenceDataStoreFactory.create(scope = scope) { File(folder, "session.preferences_pb") }

    /** Stands in for the Keystore cipher, which only exists on a device. */
    private class XorCipher(private val key: Byte) : TokenCipher {
        var broken = false

        override fun encrypt(plain: ByteArray) = plain.map { (it.toInt() xor key.toInt()).toByte() }.toByteArray()

        override fun decrypt(sealed: ByteArray): ByteArray {
            if (broken) throw GeneralSecurityException("key lost")
            return encrypt(sealed)
        }
    }

    @After
    fun cleanUp() {
        scope.cancel()
        folder.deleteRecursively()
    }

    @Test
    fun tokensRoundTripSealedAndAreRemovedOnSignOut() = runBlocking {
        val cipher = XorCipher(0x5A)
        val store = EncryptedTokenStore(dataStore, cipher)
        assertNull(store.read())
        store.write(TokenPair("access-secret", "refresh-secret"))
        assertEquals(TokenPair("access-secret", "refresh-secret"), store.read())
        val onDisk = File(folder, "session.preferences_pb").readBytes().decodeToString()
        assertFalse(onDisk.contains("access-secret"))
        store.write(null)
        assertNull(store.read())
    }

    @Test
    fun tokensThatNoLongerDecryptReadAsSignedOut() = runBlocking {
        val cipher = XorCipher(0x21)
        val store = EncryptedTokenStore(dataStore, cipher)
        store.write(TokenPair("a", "r"))
        cipher.broken = true
        assertNull(store.read())
    }
}
