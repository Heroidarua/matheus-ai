package com.o00o.adam

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.ArrowUpward
import androidx.compose.material.icons.filled.Logout
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.launch

private val Ink = Color(0xFF111111)
private val Panel = Color(0xFF202020)
private val PanelRaised = Color(0xFF2A2A2A)
private val AdaRed = Color(0xFFE53935)
private val TextMain = Color(0xFFF2F2F2)
private val TextMuted = Color(0xFFAAAAAA)

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContent { AdaTheme { AdaApp() } }
    }
}

@Composable
private fun AdaTheme(content: @Composable () -> Unit) {
    MaterialTheme(
        colorScheme = darkColorScheme(
            primary = AdaRed, onPrimary = Color.White,
            background = Ink, onBackground = TextMain,
            surface = Panel, onSurface = TextMain,
            surfaceVariant = PanelRaised, onSurfaceVariant = TextMuted
        ),
        content = content
    )
}

private data class ChatLine(val role: String, val content: String)

@Composable
private fun AdaApp() {
    val scope = rememberCoroutineScope()
    val context = LocalContext.current
    var conversationId by remember { mutableStateOf("") }
    LaunchedEffect(Unit) {
        AdaApi.initialize(context)
        conversationId = AdaApi.conversationId()
        lines = AdaApi.loadHistory().map { ChatLine(it.first, it.second) }
    }
    var email by remember { mutableStateOf("") }
    var password by remember { mutableStateOf("") }
    var loggedIn by remember { mutableStateOf(false) }
    var registerMode by remember { mutableStateOf(false) }
    var busy by remember { mutableStateOf(false) }
    var prompt by remember { mutableStateOf("") }
    var error by remember { mutableStateOf<String?>(null) }
    var lines by remember { mutableStateOf(listOf<ChatLine>()) }

    Surface(Modifier.fillMaxSize(), color = Ink) {
        Column(Modifier.fillMaxSize().padding(horizontal = 18.dp)) {
            Row(
                Modifier.fillMaxWidth().padding(top = 18.dp, bottom = 16.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                Box(
                    Modifier.size(42.dp).background(AdaRed, RoundedCornerShape(13.dp)),
                    contentAlignment = Alignment.Center
                ) { Text("A", color = Color.White, fontSize = 25.sp, fontWeight = FontWeight.Black) }
                Spacer(Modifier.width(12.dp))
                Column(Modifier.weight(1f)) {
                    Text("ADA-M", color = TextMain, fontSize = 21.sp, fontWeight = FontWeight.Bold)
                    Text("INTELIGÊNCIA PESSOAL", color = TextMuted, fontSize = 9.sp, letterSpacing = 1.7.sp)
                }
                if (loggedIn) {
                    IconButton(onClick = {
                        scope.launch { AdaApi.logout(); loggedIn = false; lines = emptyList() }
                    }) { Icon(Icons.Default.Logout, "Sair", tint = TextMuted) }
                }
            }
            HorizontalDivider(color = Color(0xFF303030))
            if (!loggedIn) {
                Spacer(Modifier.height(42.dp))
                Text(if (registerMode) "Criar sua conta" else "Entre na ADA-M", color = TextMain, fontSize = 25.sp, fontWeight = FontWeight.Bold)
                Spacer(Modifier.height(8.dp))
                Text("Sua inteligência pessoal, conectada com segurança.", color = TextMuted)
                Spacer(Modifier.height(26.dp))
                OutlinedTextField(email, { email = it }, Modifier.fillMaxWidth(), label = { Text("E-mail") }, singleLine = true, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Email), colors = adaFieldColors())
                Spacer(Modifier.height(12.dp))
                OutlinedTextField(password, { password = it }, Modifier.fillMaxWidth(), label = { Text("Senha (mínimo 10 caracteres)") }, singleLine = true, visualTransformation = PasswordVisualTransformation(), colors = adaFieldColors())
                error?.let { Text(it, color = AdaRed, modifier = Modifier.padding(top = 12.dp)) }
                Spacer(Modifier.height(18.dp))
                Button(
                    onClick = {
                        scope.launch {
                            busy = true; error = null
                            runCatching { AdaApi.authenticate(email.trim(), password, registerMode) }
                                .onSuccess { loggedIn = true }
                                .onFailure { error = it.message ?: "Não foi possível conectar." }
                            busy = false
                        }
                    },
                    enabled = !busy && email.isNotBlank() && password.length >= 10,
                    modifier = Modifier.fillMaxWidth().height(52.dp),
                    colors = ButtonDefaults.buttonColors(containerColor = AdaRed)
                ) { Text(if (busy) "Conectando..." else if (registerMode) "Criar conta" else "Entrar", fontWeight = FontWeight.Bold) }
                TextButton(onClick = { registerMode = !registerMode; error = null }, modifier = Modifier.align(Alignment.CenterHorizontally)) {
                    Text(if (registerMode) "Já tenho conta — entrar" else "Não tenho conta — cadastrar", color = TextMuted)
                }
            } else {
                if (lines.isEmpty()) {
                    Spacer(Modifier.height(48.dp))
                    Text("Como posso ajudar?", color = TextMain, fontSize = 27.sp, fontWeight = FontWeight.SemiBold)
                    Spacer(Modifier.height(8.dp))
                    Text("Converse com sua inteligência pessoal.", color = TextMuted)
                }
                LazyColumn(Modifier.weight(1f).fillMaxWidth().padding(vertical = 16.dp), verticalArrangement = Arrangement.spacedBy(14.dp)) {
                    items(lines) { line ->
                        Column(
                            Modifier.fillMaxWidth().then(if (line.role == "user") Modifier.padding(start = 42.dp) else Modifier)
                                .background(if (line.role == "user") PanelRaised else Ink, RoundedCornerShape(16.dp))
                                .padding(14.dp)
                        ) {
                            Text(if (line.role == "user") "VOCÊ" else "ADA-M", color = if (line.role == "user") TextMuted else AdaRed, fontSize = 10.sp, fontWeight = FontWeight.Bold, letterSpacing = 1.sp)
                            Spacer(Modifier.height(5.dp))
                            Text(line.content, color = TextMain, fontSize = 15.sp, lineHeight = 23.sp)
                        }
                    }
                }
                Row(
                    Modifier.fillMaxWidth().padding(bottom = 12.dp).background(Panel, RoundedCornerShape(24.dp)).padding(7.dp),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    OutlinedTextField(
                        prompt, { prompt = it }, Modifier.weight(1f),
                        placeholder = { Text("Mensagem para ADA-M...") },
                        maxLines = 5, colors = adaFieldColors()
                    )
                    Spacer(Modifier.width(6.dp))
                    FilledIconButton(
                        onClick = {
                            val question = prompt.trim()
                            if (question.isNotEmpty() && !busy) {
                                lines = lines + ChatLine("user", question); AdaApi.saveHistory(lines.map { line -> line.role to line.content }); prompt = ""; busy = true
                                scope.launch {
                                    runCatching { AdaApi.chat(lines.filter { it.role == "user" || it.role == "assistant" }.map { it.role to it.content }, conversationId) }
                                        .onSuccess { lines = lines + ChatLine("assistant", it); AdaApi.saveHistory(lines.map { line -> line.role to line.content }) }
                                        .onFailure { lines = lines + ChatLine("assistant", "Não consegui concluir: ${it.message}") }
                                    busy = false
                                }
                            }
                        },
                        enabled = prompt.isNotBlank() && !busy,
                        colors = IconButtonDefaults.filledIconButtonColors(containerColor = AdaRed)
                    ) { Icon(Icons.Default.ArrowUpward, "Enviar", tint = Color.White) }
                }
                if (busy) Text("ADA-M está respondendo...", color = TextMuted, fontSize = 12.sp, modifier = Modifier.padding(bottom = 12.dp))
            }
        }
    }
}

@Composable
private fun adaFieldColors() = OutlinedTextFieldDefaults.colors(
    focusedBorderColor = AdaRed,
    unfocusedBorderColor = Color(0xFF454545),
    focusedLabelColor = AdaRed,
    cursorColor = AdaRed
)
