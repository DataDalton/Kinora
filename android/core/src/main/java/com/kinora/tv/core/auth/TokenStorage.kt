package com.kinora.tv.core.auth

import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.stringPreferencesKey
import com.kinora.tv.core.api.KinoraJson
import com.kinora.tv.core.model.TokenPair
import kotlinx.coroutines.flow.first
import kotlinx.serialization.SerializationException
import okio.ByteString.Companion.decodeBase64
import okio.ByteString.Companion.toByteString
import java.security.GeneralSecurityException
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/** Keeps the token pair between app starts. */
interface TokenStore {
    suspend fun read(): TokenPair?

    /** Stores the pair, or removes it when tokens is null. */
    suspend fun write(tokens: TokenPair?)
}

/** Encrypts and decrypts small secrets. */
interface TokenCipher {
    fun encrypt(plain: ByteArray): ByteArray

    fun decrypt(sealed: ByteArray): ByteArray
}

/** A store that forgets everything when the process ends, for tests and previews. */
class MemoryTokenStore(private var tokens: TokenPair? = null) : TokenStore {
    override suspend fun read(): TokenPair? = tokens

    override suspend fun write(tokens: TokenPair?) {
        this.tokens = tokens
    }
}

/**
 * AES-GCM with a key that lives in the Android Keystore and never leaves it. The sealed form
 * is the random IV followed by the ciphertext and its tag.
 */
class KeystoreTokenCipher(private val keyAlias: String = DEFAULT_KEY_ALIAS) : TokenCipher {
    override fun encrypt(plain: ByteArray): ByteArray {
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.ENCRYPT_MODE, key())
        return cipher.iv + cipher.doFinal(plain)
    }

    override fun decrypt(sealed: ByteArray): ByteArray {
        if (sealed.size <= IV_BYTES) throw GeneralSecurityException("Sealed data is too short")
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(TAG_BITS, sealed, 0, IV_BYTES))
        return cipher.doFinal(sealed, IV_BYTES, sealed.size - IV_BYTES)
    }

    private fun key(): SecretKey {
        val keyStore = KeyStore.getInstance(KEYSTORE).apply { load(null) }
        (keyStore.getKey(keyAlias, null) as? SecretKey)?.let { return it }
        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, KEYSTORE)
        generator.init(
            KeyGenParameterSpec.Builder(keyAlias, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(KEY_BITS)
                .build(),
        )
        return generator.generateKey()
    }

    companion object {
        const val DEFAULT_KEY_ALIAS = "kinora.tokens"
        private const val KEYSTORE = "AndroidKeyStore"
        private const val TRANSFORMATION = "AES/GCM/NoPadding"
        private const val IV_BYTES = 12
        private const val TAG_BITS = 128
        private const val KEY_BITS = 256
    }
}

/**
 * Keeps the token pair in DataStore, sealed by the cipher. A pair that no longer decrypts,
 * such as after the Keystore key was lost in a restore, reads as signed out.
 */
class EncryptedTokenStore(private val dataStore: DataStore<Preferences>, private val cipher: TokenCipher) : TokenStore {
    override suspend fun read(): TokenPair? {
        val sealed = dataStore.data.first()[TOKENS_KEY] ?: return null
        return try {
            val bytes = sealed.decodeBase64() ?: return null
            val plain = cipher.decrypt(bytes.toByteArray())
            KinoraJson.decodeFromString(TokenPair.serializer(), plain.decodeToString())
        } catch (_: GeneralSecurityException) {
            null
        } catch (_: IllegalArgumentException) {
            null
        } catch (_: SerializationException) {
            null
        }
    }

    override suspend fun write(tokens: TokenPair?) {
        dataStore.edit { preferences ->
            if (tokens == null) {
                preferences.remove(TOKENS_KEY)
            } else {
                val plain = KinoraJson.encodeToString(TokenPair.serializer(), tokens).encodeToByteArray()
                preferences[TOKENS_KEY] = cipher.encrypt(plain).toByteString().base64()
            }
        }
    }

    companion object {
        private val TOKENS_KEY = stringPreferencesKey("sealedTokens")
    }
}
