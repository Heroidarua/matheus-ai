package com.o00o.adam

import android.content.Context
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.Cookie
import okhttp3.CookieJar
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.util.concurrent.TimeUnit
import java.util.UUID

object AdaApi {
    private const val BASE_URL = "https://o00o.com.br"
    private const val COOKIE_VAULT_KEY = "session_cookies"
    private val mediaType = "application/json; charset=utf-8".toMediaType()
    @Volatile private var appContext: Context? = null
    private val sessionCookies = mutableMapOf<String, List<Cookie>>()
    private val client = OkHttpClient.Builder()
        .cookieJar(object : CookieJar {
            override fun saveFromResponse(url: HttpUrl, cookies: List<Cookie>) {
                synchronized(sessionCookies) {
                    val current = sessionCookies[url.host].orEmpty()
                    sessionCookies[url.host] = (current.filterNot { old -> cookies.any { it.name == old.name && it.path == old.path } } + cookies)
                    persistCookies()
                }
            }
            override fun loadForRequest(url: HttpUrl): List<Cookie> =
                synchronized(sessionCookies) {
                    val now = System.currentTimeMillis()
                    sessionCookies[url.host].orEmpty().filterNot { it.expiresAt < now }
                }
        })
        .connectTimeout(20, TimeUnit.SECONDS)
        .readTimeout(120, TimeUnit.SECONDS)
        .build()

    fun initialize(context: Context) {
        appContext = context.applicationContext
        val raw = SessionVault.get(context, COOKIE_VAULT_KEY) ?: return
        runCatching {
            val array = JSONArray(raw)
            val url = BASE_URL.toHttpUrl()
            val restored = (0 until array.length()).mapNotNull { Cookie.parse(url, array.getString(it)) }
            synchronized(sessionCookies) { sessionCookies[url.host] = restored }
        }
    }

    private fun persistCookies() {
        val context = appContext ?: return
        val values = sessionCookies.values.flatten().distinctBy { "${it.name}|${it.domain}|${it.path}" }
        val array = JSONArray()
        values.forEach { array.put(it.toString()) }
        SessionVault.put(context, COOKIE_VAULT_KEY, array.toString())
    }

    fun conversationId(): String {
        val context = appContext ?: return UUID.randomUUID().toString().replace("-", "")
        val existing = SessionVault.get(context, "conversation_id")
        if (!existing.isNullOrBlank()) return existing
        val created = UUID.randomUUID().toString().replace("-", "")
        SessionVault.put(context, "conversation_id", created)
        return created
    }

    fun loadHistory(): List<Pair<String, String>> {
        val context = appContext ?: return emptyList()
        val raw = SessionVault.get(context, "chat_history") ?: return emptyList()
        return runCatching {
            val array = JSONArray(raw)
            (0 until array.length()).map { i ->
                val item = array.getJSONObject(i)
                item.getString("role") to item.getString("content")
            }
        }.getOrDefault(emptyList())
    }

    fun saveHistory(history: List<Pair<String, String>>) {
        val context = appContext ?: return
        val array = JSONArray()
        history.takeLast(100).forEach { (role, content) ->
            array.put(JSONObject().put("role", role).put("content", content))
        }
        SessionVault.put(context, "chat_history", array.toString())
    }

    suspend fun authenticate(email: String, password: String, register: Boolean) = withContext(Dispatchers.IO) {
        val path = if (register) "/api/access/register" else "/api/access/login"
        val body = JSONObject().put("email", email).put("password", password).toString()
        val result = post(path, body)
        if (register) {
            val access = result.optJSONObject("access")
            if (access?.optBoolean("authenticated") != true) throw IOException("Cadastro não confirmado.")
        } else if (!result.optBoolean("authenticated")) throw IOException("Login não confirmado.")
        runCatching { get("/api/access/me") }
    }

    suspend fun logout() = withContext(Dispatchers.IO) {
        runCatching { post("/api/access/logout", "{}") }
        synchronized(sessionCookies) { sessionCookies.clear() }
        appContext?.let { SessionVault.remove(it, COOKIE_VAULT_KEY); SessionVault.remove(it, "chat_history") }
    }

    suspend fun chat(history: List<Pair<String, String>>, conversationId: String): String = withContext(Dispatchers.IO) {
        if (history.isEmpty()) throw IOException("Digite uma mensagem.")
        val messages = JSONArray()
        history.takeLast(20).forEach { (role, content) ->
            messages.put(JSONObject().put("role", role).put("content", content))
        }
        val payload = JSONObject()
            .put("messages", messages)
            .put("conversation_id", conversationId)
            .put("mode", "normal")
            .put("response_length", "detalhada")
            .put("web_search", false)
            .put("stream", false)
        val response = post("/api/chat", payload.toString())
        response.optString("reply").takeIf { it.isNotBlank() } ?: throw IOException("A ADA-M não retornou uma resposta.")
    }

    private fun get(path: String): JSONObject {
        val request = Request.Builder().url(BASE_URL + path).get().build()
        return execute(request)
    }

    private fun post(path: String, json: String): JSONObject {
        val request = Request.Builder().url(BASE_URL + path)
            .post(json.toRequestBody(mediaType)).build()
        return execute(request)
    }

    private fun execute(request: Request): JSONObject {
        client.newCall(request).execute().use { response ->
            val raw = response.body?.string().orEmpty()
            if (!response.isSuccessful) {
                val message = runCatching { JSONObject(raw).optString("detail") }.getOrNull()
                throw IOException(message?.takeIf { it.isNotBlank() } ?: "Erro HTTP ${response.code}.")
            }
            return JSONObject(raw)
        }
    }
}
