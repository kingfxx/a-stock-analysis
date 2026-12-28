package io.github.kingfxx.investment

import android.content.Context
import android.os.Build
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/** The stored record contains a fresh 96-bit IV followed by ciphertext and tag. */
internal class LoginVault(context: Context, private val loginUrl: String) {
    private val prefs = context.getSharedPreferences("local-login", Context.MODE_PRIVATE)
    private val alias = "investment.nas.login.v1"
    private val keys get() = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
    val saved get() = prefs.contains("record")

    fun forget() {
        keys.deleteEntry(alias)
        check(prefs.edit().clear().commit())
    }

    private fun createKey(): SecretKey {
        val spec = KeyGenParameterSpec.Builder(alias,
            KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
            .setKeySize(256)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .setUserAuthenticationRequired(true)
            .setInvalidatedByBiometricEnrollment(true)
        // API 29 defaults to per-operation biometric authorization.
        if (Build.VERSION.SDK_INT >= 30) {
            spec.setUserAuthenticationParameters(0, KeyProperties.AUTH_BIOMETRIC_STRONG)
        }
        return KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
            .apply { init(spec.build()) }.generateKey()
    }

    private fun record() = Base64.decode(requireNotNull(prefs.getString("record", null)), Base64.NO_WRAP)

    fun prepare(enroll: Boolean): Cipher {
        check(enroll != saved)
        return Cipher.getInstance("AES/GCM/NoPadding").apply {
            if (enroll) {
                init(Cipher.ENCRYPT_MODE, createKey())
            } else {
                val key = requireNotNull(keys.getKey(alias, null) as? SecretKey)
                init(Cipher.DECRYPT_MODE, key, GCMParameterSpec(128, record(), 0, 12))
            }
        }
    }

    fun seal(cipher: Cipher, password: ByteArray): String {
        check(cipher.iv.size == 12)
        cipher.updateAAD(loginUrl.toByteArray())
        return Base64.encodeToString(cipher.iv + cipher.doFinal(password), Base64.NO_WRAP)
    }

    fun store(sealed: String) {
        check(prefs.edit().putString("record", sealed).commit())
    }

    fun open(cipher: Cipher): ByteArray {
        val bytes = record()
        cipher.updateAAD(loginUrl.toByteArray())
        return cipher.doFinal(bytes, 12, bytes.size - 12)
    }
}
