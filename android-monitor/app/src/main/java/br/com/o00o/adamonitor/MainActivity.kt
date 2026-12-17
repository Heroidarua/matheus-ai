package br.com.o00o.adamonitor

import android.app.Activity
import android.app.AlertDialog
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.view.Gravity
import android.view.ViewGroup
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.core.app.ActivityCompat
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL

class MainActivity : Activity() {
    private lateinit var base: EditText
    private lateinit var password: EditText
    private lateinit var status: TextView

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val root = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(28, 36, 28, 24); setBackgroundColor(0xFFF3EEE8.toInt()) }
        root.addView(TextView(this).apply { text = "ADA-M MONITOR"; textSize = 25f; setTextColor(0xFF684B38.toInt()) })
        root.addView(TextView(this).apply { text = "Acesso administrativo seguro"; textSize = 14f; setTextColor(0xFF78685D.toInt()) })
        base = EditText(this).apply { setSingleLine(); hint = "Servidor"; setText(SecureStore.base(this@MainActivity)) }
        password = EditText(this).apply { setSingleLine(); hint = "Senha administrativa"; inputType = 129 }
        status = TextView(this).apply { text = "Entre com a senha ADM para ativar o monitor."; setPadding(0, 16, 0, 16) }
        root.addView(base, ViewGroup.LayoutParams(-1, -2)); root.addView(password, ViewGroup.LayoutParams(-1, -2))
        root.addView(Button(this).apply { text = "Conectar e ativar"; setOnClickListener { login() } }, ViewGroup.LayoutParams(-1, -2))
        root.addView(Button(this).apply { text = "Desativar monitor"; setOnClickListener { stopService(Intent(this@MainActivity, MonitorService::class.java)); SecureStore.clear(this@MainActivity); status.text = "Monitor desativado e sessão local removida." } }, ViewGroup.LayoutParams(-1, -2))
        root.addView(status)
        setContentView(root)
        if (Build.VERSION.SDK_INT >= 33) ActivityCompat.requestPermissions(this, arrayOf(android.Manifest.permission.POST_NOTIFICATIONS), 40)
    }

    private fun login() {
        val server = base.text.toString().trim().trimEnd('/')
        val secret = password.text.toString()
        if (!server.startsWith("https://") || secret.isBlank()) { status.text = "Informe um endereço HTTPS e a senha ADM."; return }
        status.text = "Validando acesso..."
        Thread {
            try {
                val conn = (URL("$server/api/admin/notifications/login").openConnection() as HttpURLConnection).apply {
                    requestMethod = "POST"; connectTimeout = 12000; readTimeout = 12000; doOutput = true
                    setRequestProperty("Content-Type", "application/json")
                }
                conn.outputStream.use { it.write(JSONObject().put("password", secret).toString().toByteArray()) }
                val code = conn.responseCode
                val cookie = conn.getHeaderField("Set-Cookie")?.substringBefore(";")
                val body = (if (code in 200..299) conn.inputStream else conn.errorStream)?.bufferedReader()?.use { it.readText() } ?: ""
                conn.disconnect()
                if (code !in 200..299 || cookie.isNullOrBlank()) throw Exception(if (body.contains("detail")) JSONObject(body).optString("detail") else "Falha de autenticação (HTTP $code).")
                SecureStore.save(this, server, cookie)
                runOnUiThread {
                    password.text.clear()
                    if (!Settings.canDrawOverlays(this)) {
                        status.text = "Permita aparecer sobre outros apps para usar a bolha flutuante."
                        startActivity(Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:$packageName")))
                    } else activate()
                }
            } catch (e: Exception) { runOnUiThread { status.text = e.message ?: "Não foi possível conectar." } }
        }.start()
    }

    private fun activate() {
        if (!Settings.canDrawOverlays(this)) { status.text = "A permissão de sobreposição ainda não foi concedida."; return }
        if (Build.VERSION.SDK_INT >= 26) startForegroundService(Intent(this, MonitorService::class.java))
        else startService(Intent(this, MonitorService::class.java))
        status.text = "Conectado. A bolha ADA-M ficará disponível sobre outros aplicativos."
        Toast.makeText(this, "ADA-M Monitor ativado", Toast.LENGTH_LONG).show()
    }

    override fun onResume() {
        super.onResume()
        if (SecureStore.cookie(this).isNotBlank() && Settings.canDrawOverlays(this) && !MonitorService.running) activate()
    }
}
