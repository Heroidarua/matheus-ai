package br.com.o00o.adamonitor

import android.app.*
import android.content.Intent
import android.graphics.PixelFormat
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.provider.Settings
import android.view.Gravity
import android.view.MotionEvent
import android.view.WindowManager
import android.widget.LinearLayout
import android.widget.TextView
import androidx.core.app.NotificationCompat
import org.json.JSONArray
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.time.Instant
import kotlin.concurrent.thread

class MonitorService : Service() {
    private lateinit var wm: WindowManager
    private var bubble: TextView? = null
    private var panel: LinearLayout? = null
    private var panelSummary: TextView? = null
    private val handler = Handler(Looper.getMainLooper())
    private var count = 0
    private val poll = object : Runnable {
        override fun run() {
            refresh()
            handler.postDelayed(this, 60_000)
        }
    }

    override fun onCreate() {
        super.onCreate()
        running = true
        val channel = "ada_monitor"
        if (Build.VERSION.SDK_INT >= 26) {
            getSystemService(NotificationManager::class.java).createNotificationChannel(
                NotificationChannel(channel, "ADA-M Monitor", NotificationManager.IMPORTANCE_LOW)
            )
        }
        val open = PendingIntent.getActivity(
            this, 1, Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        startForeground(
            71,
            NotificationCompat.Builder(this, channel)
                .setSmallIcon(android.R.drawable.ic_dialog_info)
                .setContentTitle("ADA-M Monitor ativo")
                .setContentText("Acompanhando cadastros, Pix e assinaturas")
                .setContentIntent(open)
                .setOngoing(true)
                .build()
        )
        if (Settings.canDrawOverlays(this)) createBubble()
        handler.post(poll)
    }

    private fun createBubble() {
        wm = getSystemService(WINDOW_SERVICE) as WindowManager
        val type = if (Build.VERSION.SDK_INT >= 26) WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY else WindowManager.LayoutParams.TYPE_PHONE
        val params = WindowManager.LayoutParams(
            58, 58, type,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
            PixelFormat.TRANSLUCENT
        ).apply { gravity = Gravity.TOP or Gravity.END; x = 18; y = 260 }
        bubble = TextView(this).apply {
            text = "ADA"
            textSize = 15f
            setTextColor(0xFFFFFFFF.toInt())
            gravity = Gravity.CENTER
            setBackgroundColor(0xFF79563F.toInt())
            elevation = 12f
            setOnTouchListener(object : android.view.View.OnTouchListener {
                var sx = 0f
                var sy = 0f
                var ox = 0
                var oy = 0
                var moved = false
                override fun onTouch(v: android.view.View, e: MotionEvent): Boolean {
                    when (e.action) {
                        MotionEvent.ACTION_DOWN -> {
                            sx = e.rawX; sy = e.rawY; ox = params.x; oy = params.y; moved = false
                            return true
                        }
                        MotionEvent.ACTION_MOVE -> {
                            val dx = (sx - e.rawX).toInt()
                            val dy = (e.rawY - sy).toInt()
                            if (kotlin.math.abs(dx) + kotlin.math.abs(dy) > 8) moved = true
                            params.x = (ox + dx).coerceAtLeast(0)
                            params.y = (oy + dy).coerceAtLeast(0)
                            wm.updateViewLayout(v, params)
                            return true
                        }
                        MotionEvent.ACTION_UP -> {
                            if (!moved) togglePanel()
                            return true
                        }
                    }
                    return true
                }
            })
        }
        try { wm.addView(bubble, params) } catch (_: Exception) { bubble = null }
    }

    private fun togglePanel() {
        if (panel != null) {
            try { wm.removeView(panel) } catch (_: Exception) {}
            panel = null
            panelSummary = null
            return
        }
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(24, 20, 24, 20)
            setBackgroundColor(0xFFFFFAF5.toInt())
            elevation = 18f
        }
        val title = TextView(this).apply {
            text = "ADA-M · CENTRAL DE EVENTOS"
            textSize = 16f
            setTextColor(0xFF684B38.toInt())
        }
        val summary = TextView(this).apply {
            text = "$count assinatura(s) ativa(s)"
            setTextColor(0xFF30251F.toInt())
            setPadding(0, 14, 0, 8)
        }
        val refreshBtn = TextView(this).apply {
            text = "ATUALIZAR AGORA"
            setTextColor(0xFF79563F.toInt())
            setPadding(0, 12, 0, 8)
            setOnClickListener { refresh() }
        }
        val site = TextView(this).apply {
            text = "ABRIR PAINEL ADM"
            setTextColor(0xFF79563F.toInt())
            setPadding(0, 8, 0, 4)
            setOnClickListener {
                startActivity(Intent(this@MonitorService, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            }
        }
        box.addView(title)
        box.addView(summary)
        box.addView(refreshBtn)
        box.addView(site)
        panel = box
        panelSummary = summary
        val type = if (Build.VERSION.SDK_INT >= 26) WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY else WindowManager.LayoutParams.TYPE_PHONE
        try {
            wm.addView(
                box,
                WindowManager.LayoutParams(
                    310, -2, type,
                    WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
                    PixelFormat.TRANSLUCENT
                ).apply { gravity = Gravity.TOP or Gravity.END; x = 18; y = 330 }
            )
        } catch (_: Exception) { panel = null; panelSummary = null }
        updatePanel(emptyList())
    }

    private fun fetchJson(path: String, cookie: String): JSONObject {
        val connection = (URL(SecureStore.base(this) + path).openConnection() as HttpURLConnection).apply {
            connectTimeout = 12_000
            readTimeout = 12_000
            requestMethod = "GET"
            setRequestProperty("Cookie", cookie)
            setRequestProperty("Cache-Control", "no-cache")
            setRequestProperty("Accept", "application/json")
        }
        try {
            val code = connection.responseCode
            if (code !in 200..299) throw IllegalStateException("HTTP $code")
            return JSONObject(connection.inputStream.bufferedReader().use { it.readText() })
        } finally {
            connection.disconnect()
        }
    }

    private fun idsFrom(array: JSONArray): Set<String> {
        val result = mutableSetOf<String>()
        for (i in 0 until array.length()) {
            val value = array.opt(i)
            val id = if (value is JSONObject) value.optString("id") else value?.toString().orEmpty()
            if (id.isNotBlank() && id != "null") result.add(id)
        }
        return result
    }

    private fun refresh() {
        val cookie = SecureStore.cookie(this)
        if (cookie.isBlank()) return
        thread {
            try {
                val accountsJson = fetchJson("/api/admin/access/accounts?q=", cookie)
                val paymentsJson = fetchJson("/api/admin/pix/payments?status=all", cookie)
                val accounts = accountsJson.optJSONArray("accounts") ?: JSONArray()
                val payments = paymentsJson.optJSONArray("payments") ?: JSONArray()

                val oldSnapshot = runCatching { JSONObject(SecureStore.snapshot(this).ifBlank { "{}" }) }.getOrDefault(JSONObject())
                val initialized = oldSnapshot.optBoolean("initialized", false)
                val oldAccountIds = idsFrom(oldSnapshot.optJSONArray("account_ids") ?: JSONArray())
                val oldPaymentStates = oldSnapshot.optJSONObject("payment_states") ?: JSONObject()

                val active = mutableListOf<JSONObject>()
                val currentAccountIds = JSONArray()
                for (i in 0 until accounts.length()) {
                    val account = accounts.optJSONObject(i) ?: continue
                    val id = account.optString("id")
                    if (id.isBlank()) continue
                    currentAccountIds.put(id)
                    if (initialized && id !in oldAccountIds) {
                        notifyEvent("new_account_$id", "Novo cadastro na ADA-M", account.optString("email"))
                    }
                    val expiry = account.optString("expires_at")
                    val validExpiry = runCatching { Instant.parse(expiry).toEpochMilli() > System.currentTimeMillis() }.getOrDefault(false)
                    if (account.optString("account_status") == "active" &&
                        account.optString("subscription_status") == "active" && validExpiry) active.add(account)
                }

                val currentPaymentStates = JSONObject()
                for (i in 0 until payments.length()) {
                    val payment = payments.optJSONObject(i) ?: continue
                    val id = payment.optString("id")
                    if (id.isBlank()) continue
                    val status = payment.optString("status", "unknown")
                    val proofUploaded = payment.optBoolean("proof_available", false)
                    val email = payment.optString("email", "Conta ADA-M")
                    val previous = oldPaymentStates.optJSONObject(id)
                    currentPaymentStates.put(id, JSONObject().put("status", status).put("proof", proofUploaded))

                    if (!initialized || previous == null) {
                        if (initialized && status == "pending") {
                            notifyEvent("pix_request_$id", "Nova solicitação Pix", "$email · R$ 20,00")
                        }
                        continue
                    }
                    val previousStatus = previous.optString("status")
                    val previousProof = previous.optBoolean("proof", false)
                    if (!previousProof && proofUploaded) {
                        notifyEvent("pix_proof_$id", "Comprovante Pix enviado", "$email · aguardando conferência")
                    }
                    if (previousStatus != status) {
                        when (status) {
                            "paid" -> notifyEvent("pix_paid_$id", "Pix confirmado", "$email · pagamento marcado como recebido")
                            "approved" -> notifyEvent("subscription_$id", "Assinatura liberada", "$email · acesso aprovado")
                            "rejected" -> notifyEvent("pix_rejected_$id", "Pagamento recusado", email)
                        }
                    }
                }

                val newSnapshot = JSONObject()
                    .put("initialized", true)
                    .put("account_ids", currentAccountIds)
                    .put("payment_states", currentPaymentStates)
                SecureStore.saveSnapshot(this, newSnapshot.toString())

                val activeCount = active.size
                handler.post {
                    count = activeCount
                    bubble?.text = if (count > 99) "99+" else count.toString()
                    updatePanel(active)
                }
            } catch (_: Exception) {
                // Mantém o último estado salvo; a próxima consulta tentará novamente.
            }
        }
    }

    private fun updatePanel(active: List<JSONObject>) {
        val lines = active.take(8).joinToString("\n") { it.optString("email") }
        panelSummary?.text = "$count assinatura(s) ativa(s)" + if (lines.isNotBlank()) "\n$lines" else ""
    }

    private fun notifyEvent(key: String, title: String, message: String) {
        val manager = getSystemService(NotificationManager::class.java)
        val channel = "ada_monitor_events"
        if (Build.VERSION.SDK_INT >= 26) {
            manager.createNotificationChannel(NotificationChannel(channel, "Cadastros, Pix e assinaturas", NotificationManager.IMPORTANCE_HIGH))
        }
        manager.notify(
            key.hashCode(),
            NotificationCompat.Builder(this, channel)
                .setSmallIcon(android.R.drawable.ic_dialog_info)
                .setContentTitle(title)
                .setContentText(message)
                .setStyle(NotificationCompat.BigTextStyle().bigText(message))
                .setAutoCancel(true)
                .build()
        )
    }

    override fun onDestroy() {
        handler.removeCallbacks(poll)
        try {
            bubble?.let { wm.removeView(it) }
            panel?.let { wm.removeView(it) }
        } catch (_: Exception) {}
        running = false
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    companion object {
        @Volatile var running = false
    }
}
