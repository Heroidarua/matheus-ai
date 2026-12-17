package br.com.o00o.adamonitor

import android.app.*
import android.content.Context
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
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import kotlin.concurrent.thread

class MonitorService : Service() {
    private lateinit var wm: WindowManager
    private var bubble: TextView? = null
    private var panel: LinearLayout? = null
    private val handler = Handler(Looper.getMainLooper())
    private var lastIds: Set<String>? = null
    private var count = 0
    private val poll = object : Runnable { override fun run() { refresh(); handler.postDelayed(this, 60_000) } }

    override fun onCreate() {
        super.onCreate(); running = true
        val channel = "ada_monitor"
        if (Build.VERSION.SDK_INT >= 26) getSystemService(NotificationManager::class.java).createNotificationChannel(NotificationChannel(channel, "ADA-M Monitor", NotificationManager.IMPORTANCE_LOW))
        val open = PendingIntent.getActivity(this, 1, Intent(this, MainActivity::class.java), PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        startForeground(71, NotificationCompat.Builder(this, channel).setSmallIcon(android.R.drawable.ic_dialog_info).setContentTitle("ADA-M Monitor ativo").setContentText("Acompanhando assinaturas administrativas").setContentIntent(open).setOngoing(true).build())
        if (Settings.canDrawOverlays(this)) createBubble()
        handler.post(poll)
    }

    private fun createBubble() {
        wm = getSystemService(WINDOW_SERVICE) as WindowManager
        val type = if (Build.VERSION.SDK_INT >= 26) WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY else WindowManager.LayoutParams.TYPE_PHONE
        val p = WindowManager.LayoutParams(58, 58, type, WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN, PixelFormat.TRANSLUCENT).apply { gravity = Gravity.TOP or Gravity.END; x = 18; y = 260 }
        bubble = TextView(this).apply {
            text = "ADA"; textSize = 15f; setTextColor(0xFFFFFFFF.toInt()); gravity = Gravity.CENTER
            setBackgroundColor(0xFF79563F.toInt()); elevation = 12f
            setOnTouchListener(object : android.view.View.OnTouchListener {
                var sx=0f; var sy=0f; var ox=0; var oy=0; var moved=false
                override fun onTouch(v: android.view.View, e: MotionEvent): Boolean {
                    when(e.action) {
                        MotionEvent.ACTION_DOWN -> { sx=e.rawX; sy=e.rawY; ox=p.x; oy=p.y; moved=false; return true }
                        MotionEvent.ACTION_MOVE -> { val dx=(sx-e.rawX).toInt(); val dy=(e.rawY-sy).toInt(); if(kotlin.math.abs(dx)+kotlin.math.abs(dy)>8)moved=true; p.x=(ox+dx).coerceAtLeast(0); p.y=(oy+dy).coerceAtLeast(0); wm.updateViewLayout(v,p); return true }
                        MotionEvent.ACTION_UP -> { if(!moved) togglePanel(); return true }
                    }; return true
                }
            })
        }
        try { wm.addView(bubble,p) } catch (_: Exception) { bubble=null }
    }

    private fun togglePanel() {
        if(panel!=null){ try{wm.removeView(panel)}catch(_:Exception){}; panel=null; return }
        val box=LinearLayout(this).apply { orientation=LinearLayout.VERTICAL; setPadding(24,20,24,20); setBackgroundColor(0xFFFFFAF5.toInt()); elevation=18f }
        val title=TextView(this).apply { text="ADA-M · ASSINATURAS"; textSize=16f; setTextColor(0xFF684B38.toInt()) }
        val summary=TextView(this).apply { text="$count assinatura(s) ativa(s)"; setTextColor(0xFF30251F.toInt()); setPadding(0,14,0,8) }
        val refreshBtn=TextView(this).apply { text="ATUALIZAR AGORA"; setTextColor(0xFF79563F.toInt()); setPadding(0,12,0,8); setOnClickListener { refresh() } }
        val site=TextView(this).apply { text="ABRIR PAINEL ADM"; setTextColor(0xFF79563F.toInt()); setPadding(0,8,0,4); setOnClickListener { startActivity(Intent(this@MonitorService,MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) } }
        box.addView(title); box.addView(summary); box.addView(refreshBtn); box.addView(site); panel=box
        val type=if(Build.VERSION.SDK_INT>=26)WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY else WindowManager.LayoutParams.TYPE_PHONE
        try { wm.addView(box,WindowManager.LayoutParams(300,-2,type,WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,PixelFormat.TRANSLUCENT).apply{gravity=Gravity.TOP or Gravity.END;x=18;y=330}) } catch(_:Exception){panel=null}
        box.tag=summary
    }

    private fun refresh() {
        val cookie=SecureStore.cookie(this); if(cookie.isBlank()) return
        thread {
            try {
                val conn=(URL(SecureStore.base(this)+"/api/admin/access/accounts?q=").openConnection() as HttpURLConnection).apply { connectTimeout=12000;readTimeout=12000;setRequestProperty("Cookie",cookie);setRequestProperty("Cache-Control","no-cache") }
                if(conn.responseCode==401){conn.disconnect();return@thread}
                val json=JSONObject(conn.inputStream.bufferedReader().use{it.readText()});conn.disconnect()
                val arr=json.optJSONArray("accounts") ?: return@thread
                val now=System.currentTimeMillis(); val active=mutableListOf<JSONObject>()
                for(i in 0 until arr.length()){
                    val a=arr.getJSONObject(i); val expiry=a.optString("expires_at")
                    val activeSub=a.optString("account_status")=="active" && a.optString("subscription_status")=="active" && expiry.isNotBlank() && runCatching{java.time.Instant.parse(expiry).toEpochMilli()>now}.getOrDefault(false)
                    if(activeSub)active.add(a)
                }
                val ids=active.map{it.optString("id")}.toSet()
                val previous=lastIds
                if(previous!=null) active.filter{it.optString("id") !in previous}.forEach{notifyNew(it.optString("email"))}
                lastIds=ids;count=active.size
                handler.post {
                    bubble?.text=if(count>99)"99+" else count.toString()
                    panel?.tag?.let { (it as? TextView)?.text="$count assinatura(s) ativa(s)\n"+active.take(8).joinToString("\n"){a->a.optString("email")} }
                }
            } catch (_: Exception) {}
        }
    }

    private fun notifyNew(email:String) {
        val n=getSystemService(NotificationManager::class.java)
        val channel="ada_monitor_events"
        if(Build.VERSION.SDK_INT>=26)n.createNotificationChannel(NotificationChannel(channel,"Novas assinaturas",NotificationManager.IMPORTANCE_HIGH))
        n.notify((email.hashCode()),NotificationCompat.Builder(this,channel).setSmallIcon(android.R.drawable.ic_dialog_info).setContentTitle("Nova assinatura na ADA-M").setContentText(email+" está com acesso ativo.").setAutoCancel(true).build())
    }

    override fun onDestroy(){handler.removeCallbacks(poll);try{bubble?.let{wm.removeView(it)};panel?.let{wm.removeView(it)}}catch(_:Exception){};running=false;super.onDestroy()}
    override fun onBind(intent:Intent?):IBinder?=null
    companion object { @Volatile var running=false }
}
