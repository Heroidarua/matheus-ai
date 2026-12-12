(() => {
  'use strict';

  // Avisos publicados pelo painel administrativo do chat.
  // O antigo sino/central Push foi removido desta interface.
  const overlay = document.createElement('div');
  overlay.className = 'ada-chat-broadcast-overlay';
  overlay.hidden = true;
  overlay.setAttribute('aria-hidden', 'true');
  overlay.innerHTML = '<section class="ada-chat-broadcast-card" role="dialog" aria-modal="true" aria-labelledby="ada-chat-broadcast-title" aria-describedby="ada-chat-broadcast-body"><div class="ada-chat-broadcast-kicker">MENSAGEM OFICIAL ADA-M</div><h2 id="ada-chat-broadcast-title"></h2><p id="ada-chat-broadcast-body" class="ada-chat-broadcast-body"></p><time></time><button type="button" class="ada-chat-broadcast-confirm">Entendi</button></section>';
  document.body.append(overlay);

  const kicker = overlay.querySelector('.ada-chat-broadcast-kicker');
  const title = overlay.querySelector('h2');
  const body = overlay.querySelector('.ada-chat-broadcast-body');
  const time = overlay.querySelector('time');
  const confirm = overlay.querySelector('button');
  let active = null;
  let busy = false;
  let polling = false;

  async function api(path, options = {}) {
    const response = await fetch(path, {
      credentials: 'same-origin',
      ...options,
      headers: { 'Content-Type': 'application/json', ...(options.headers || {}) }
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.detail || 'Não foi possível concluir.');
    return data;
  }

  function open(message) {
    active = message;
    overlay.dataset.kind = message.kind || 'info';
    kicker.textContent = message.kind === 'important' ? 'AVISO IMPORTANTE ADA-M' : message.kind === 'maintenance' ? 'MANUTENÇÃO ADA-M' : message.kind === 'update' ? 'NOVIDADE ADA-M' : 'MENSAGEM OFICIAL ADA-M';
    title.textContent = message.title || 'Comunicado ADA-M';
    body.textContent = message.body || '';
    time.textContent = message.created_at
      ? new Date(message.created_at).toLocaleString('pt-BR')
      : '';
    overlay.hidden = false;
    overlay.setAttribute('aria-hidden', 'false');
    document.body.classList.add('ada-chat-broadcast-open');
    confirm.focus();
  }

  async function refresh() {
    if (polling || busy || document.hidden || active) return;
    polling = true;
    try {
      const result = await api('/api/chat/broadcasts');
      const message = Array.isArray(result.messages) ? result.messages[0] : null;
      if (message) open(message);
    } catch (_) {
      // Erros temporários são recuperados na próxima consulta.
    } finally {
      polling = false;
    }
  }

  async function acknowledge() {
    if (!active || busy) return;
    busy = true;
    confirm.disabled = true;
    try {
      await api('/api/chat/broadcasts/' + encodeURIComponent(active.id) + '/read', {
        method: 'POST'
      });
      active = null;
      overlay.hidden = true;
      overlay.setAttribute('aria-hidden', 'true');
      document.body.classList.remove('ada-chat-broadcast-open');
      await refresh();
    } catch (_) {
      time.textContent = 'Não foi possível confirmar. Tente novamente.';
    } finally {
      busy = false;
      confirm.disabled = false;
    }
  }

  confirm.addEventListener('click', acknowledge);
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) refresh();
  });

  refresh();
  window.setInterval(refresh, 12000);
})();
