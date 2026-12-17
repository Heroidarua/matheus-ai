package br.com.o00o.adamonitor

import android.content.Context
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey

object SecureStore {
    private fun prefs(context: Context) = EncryptedSharedPreferences.create(
        context, "ada_monitor_secure",
        MasterKey.Builder(context).setKeyScheme(MasterKey.KeyScheme.AES256_GCM).build(),
        EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
        EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM
    )
    fun save(context: Context, base: String, cookie: String) {
        prefs(context).edit().putString("base", base.trimEnd('/')).putString("cookie", cookie).apply()
    }
    fun base(context: Context) = prefs(context).getString("base", "https://o00o.com.br") ?: "https://o00o.com.br"
    fun cookie(context: Context) = prefs(context).getString("cookie", "") ?: ""
    fun snapshot(context: Context) = prefs(context).getString("monitor_snapshot", "") ?: ""
    fun saveSnapshot(context: Context, value: String) {
        prefs(context).edit().putString("monitor_snapshot", value).apply()
    }
    fun clear(context: Context) {
        prefs(context).edit().remove("cookie").remove("monitor_snapshot").apply()
    }
}
