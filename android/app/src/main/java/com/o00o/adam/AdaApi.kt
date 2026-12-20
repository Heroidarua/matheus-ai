package com.o00o.adam

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.Cookie
import okhttp3.CookieJar
import okhttp3.HttpUrl
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.util.concurrent.TimeUnit

object AdaApi {
    private const val BASE_URL = "https://o00o.com.br"
    private val mediaType = "application/json; charset=utf-8".toMediaType()
    private val sessionCookies = mutableMapOf<String, List<Cookie>>()
    private val client = OkHttpClient.Builder()
        .cookieJar(object : CookieJar {
            override fun saveFromResponse(url: HttpUrl, cookies: List<Cookie>) {
                synchronized(sessionCookies) { sessionCookies[url.host] = cookies }
            }
            override fun loadForRequest(url: HttpUrl): List<Cookie> =
                synchronized(sessionCookies) { sessionCookies[url.host].orEmpty().filterNot { it.expiresAt < System.currentTimeMillis() } }
        })
        .connectTimeout(20, TimeUnit.SECONDS)
        .readTimeout(120, TimeUnit.SECONDS)
        .build()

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
    }

    suspend fun chat(history: List<Pair<String, String>>): String = withContext(Dispatchers.IO) {
        if (history.isEmpty()) throw IOException("Digite uma mensagem.")
        val messages = JSONArray()
        history.takeLast(20).forEach { (role, content) ->
            messages.put(JSONObject().put("role", role).put("content", content))
        }
        val payload = JSONObject()
            .put("messages", messages)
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
