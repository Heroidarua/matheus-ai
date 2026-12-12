(() => {
  const icon = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9"/><path d="M10 21h4"/></svg>';
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'ada-notify-launcher';
  button.setAttribute('aria-label', 'Central de notificações');
  button.innerHTML = icon + '<span class="ada-notify-count" hidden>0</span>';

  const panel = document.createElement('section');
  panel.className = 'ada-notify-panel';
  panel.hidden = true;
  panel.innerHTML = '<div class="ada-notify-head"><h2>Notificações ADA-M</h2><button type="button" class="ada-notify-close" aria-label="Fechar">×</button></div><div class="ada-notify-status" role="status">Carregando...</div><button type="button" class="ada-notify-action">Ativar notificações neste dispositivo</button><div class="ada-notify-list"></div>';

  const modal = document.createElement('div');
  modal.className = 'ada-announcement-overlay';
  modal.hidden = true;
  modal.innerHTML = '<section class="ada-announcement-modal" role="dialog" aria-modal="true" aria-labelledby="ada-announcement-title" aria-describedby="ada-announcement-body"><div class="ada-announcement-kicker">COMUNICADO ADA-M</div><button type="button" class="ada-announcement-x" aria-label="Fechar comunicado">×</button><h2 id="ada-announcement-title"></h2><p id="ada-announcement-body"></p><time class="ada-announcement-date"></time><button type="button" class="ada-announcement-confirm">Entendi</button></section>';

  document.body.append(button, panel, modal);

  const status = panel.querySelector('.ada-notify-status');
  const action = panel.querySelector('.ada-notify-action');
  const list = panel.querySelector('.ada-notify-list');
  const count = button.querySelector('.ada-notify-count');
  const modalTitle = modal.querySelector('#ada-announcement-title');
  const modalBody = modal.querySelector('#ada-announcement-body');
  const modalDate = modal.querySelector('.ada-announcement-date');
  const confirmButton = modal.querySelector('.ada-announcement-confirm');
  let config = null;
  let isSubscribed = false;
  let activeAnnouncement = null;

  const b64 = value => {
    const padding = '='.repeat((4 - value.length % 4) % 4);
    return Uint8Array.from(atob((value + padding).replace(/-/g, '+').replace(/_/g, '/')), char => char.charCodeAt(0));
  };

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

  async function markRead(item) {
    if (!item || item.read) return;
    await api('/api/notifications/announcements/' + encodeURIComponent(item.id) + '/read', { method: 'POST' });
    item.read = true;
  }

  function closeAnnouncement() {
    modal.hidden = true;
    document.body.classList.remove('ada-announcement-open');
    activeAnnouncement = null;
  }

  async function acknowledgeAnnouncement() {
    const item = activeAnnouncement;
    confirmButton.disabled = true;
    try {
      await markRead(item);
      closeAnnouncement();
      await refresh();
    } catch (error) {
      modal.querySelector('.ada-announcement-date').textContent = error.message;
    } finally {
      confirmButton.disabled = false;
    }
  }

  function showAnnouncement(item) {
    if (!item) return;
    activeAnnouncement = item;
    modalTitle.textContent = item.title || 'Aviso da ADA-M';
    modalBody.textContent = item.body || '';
    modalDate.textContent = item.created_at ? new Date(item.created_at).toLocaleString('pt-BR') : '';
    modal.hidden = false;
    document.body.classList.add('ada-announcement-open');
    confirmButton.focus();
  }

  async function refresh(options = {}) {
    try {
      const [state, history] = await Promise.all([
        api('/api/notifications/status'),
        api('/api/notifications/announcements')
      ]);
      isSubscribed = state.subscribed;
      status.textContent = state.subscribed
        ? 'Este dispositivo está autorizado a receber avisos.'
        : 'Ative para receber avisos mesmo fora da ADA-M.';
      action.textContent = state.subscribed
        ? 'Desativar notificações neste dispositivo'
        : 'Ativar notificações neste dispositivo';
      action.disabled = false;

      list.replaceChildren();
      const items = history.announcements || [];
      const unread = items.filter(item => !item.read).length;
      count.textContent = unread > 9 ? '9+' : String(unread);
      count.hidden = !unread;

      if (!items.length) {
        const empty = document.createElement('p');
        empty.className = 'ada-notify-status';
        empty.textContent = 'Nenhum comunicado por enquanto.';
        list.append(empty);
      }

      items.forEach(item => {
        const row = document.createElement('article');
        row.className = 'ada-notify-item' + (item.read ? '' : ' unread');
        const title = document.createElement('strong');
        title.textContent = item.title;
        const body = document.createElement('p');
        body.textContent = item.body;
        const date = document.createElement('small');
        date.textContent = new Date(item.created_at).toLocaleString('pt-BR');
        row.append(title, body, date);
        row.addEventListener('click', () => showAnnouncement(item));
        list.append(row);
      });

      if (options.showUnread && !modal.hidden) return;
      if (options.showUnread) {
        const params = new URLSearchParams(location.search);
        const queryId = params.get('adaAnnouncement');
        const requestedId = options.announcementId ? String(options.announcementId) : queryId;
        const selected = requestedId
          ? items.find(item => String(item.id) === requestedId)
          : items.find(item => !item.read);
        if (queryId) {
          params.delete('adaAnnouncement');
          const query = params.toString();
          historyReplace(query ? location.pathname + '?' + query + location.hash : location.pathname + location.hash);
        }
        if (selected) showAnnouncement(selected);
      }
    } catch (error) {
      status.textContent = error.message;
    }
  }

  function historyReplace(url) {
    if (window.history && typeof window.history.replaceState === 'function') {
      window.history.replaceState({}, '', url);
    }
  }

  // Mural administrativo do chat, independente de inscrição Push/Service Worker.
  const chatBroadcastOverlay = document.createElement('div');
  chatBroadcastOverlay.className = 'ada-chat-broadcast-overlay';
  chatBroadcastOverlay.hidden = true;
  chatBroadcastOverlay.innerHTML = '<section class="ada-chat-broadcast-card" role="dialog" aria-modal="true" aria-labelledby="ada-chat-broadcast-title"><div class="ada-chat-broadcast-kicker">MENSAGEM OFICIAL ADA-M</div><h2 id="ada-chat-broadcast-title"></h2><p class="ada-chat-broadcast-body"></p><time></time><button type="button">Entendi</button></section>';
  document.body.append(chatBroadcastOverlay);
  const chatBroadcastTitle = chatBroadcastOverlay.querySelector('h2');
  const chatBroadcastBody = chatBroadcastOverlay.querySelector('p');
  const chatBroadcastTime = chatBroadcastOverlay.querySelector('time');
  const chatBroadcastButton = chatBroadcastOverlay.querySelector('button');
  let activeChatBroadcast = null;
  let chatBroadcastBusy = false;

  async function refreshChatBroadcasts() {
    if (chatBroadcastBusy || document.hidden || activeChatBroadcast || !modal.hidden) return;
    chatBroadcastBusy = true;
    try {
      const response = await api('/api/chat/broadcasts');
      const next = (response.messages || [])[0];
      if (!next) return;
      activeChatBroadcast = next;
      chatBroadcastTitle.textContent = next.title || 'Comunicado ADA-M';
      chatBroadcastBody.textContent = next.body || '';
      chatBroadcastTime.textContent = next.created_at ? new Date(next.created_at).toLocaleString('pt-BR') : '';
      chatBroadcastOverlay.hidden = false;
      document.body.classList.add('ada-announcement-open');
      chatBroadcastButton.focus();
    } catch (_) {
      // Falhas transitórias serão recuperadas na próxima consulta.
    } finally {
      chatBroadcastBusy = false;
    }
  }

  async function acknowledgeChatBroadcast() {
    if (!activeChatBroadcast) return;
    chatBroadcastButton.disabled = true;
    try {
      await api('/api/chat/broadcasts/' + encodeURIComponent(activeChatBroadcast.id) + '/read', { method: 'POST' });
      activeChatBroadcast = null;
      chatBroadcastOverlay.hidden = true;
      document.body.classList.remove('ada-announcement-open');
      await refreshChatBroadcasts();
    } catch (_) {
      chatBroadcastTime.textContent = 'Não foi possível confirmar. Tente novamente.';
    } finally {
      chatBroadcastButton.disabled = false;
    }
  }
  chatBroadcastButton.addEventListener('click', acknowledgeChatBroadcast);
  chatBroadcastOverlay.addEventListener('click', event => {
    if (event.target === chatBroadcastOverlay) acknowledgeChatBroadcast();
  });
  refreshChatBroadcasts();
  window.setInterval(refreshChatBroadcasts, 12000);
  document.addEventListener('visibilitychange', refreshChatBroadcasts);

  async function init() {
    try {
      config = await api('/api/notifications/config');
      if (!config.enabled) {
        button.hidden = true;
        return;
      }
      await refresh({ showUnread: true });
    } catch (_) {
      button.hidden = true;
    }
  }

  button.addEventListener('click', () => {
    panel.hidden = !panel.hidden;
    if (!panel.hidden) refresh();
  });
  panel.querySelector('.ada-notify-close').addEventListener('click', () => { panel.hidden = true; });
  modal.querySelector('.ada-announcement-x').addEventListener('click', acknowledgeAnnouncement);
  confirmButton.addEventListener('click', acknowledgeAnnouncement);
  modal.addEventListener('click', event => {
    if (event.target === modal) acknowledgeAnnouncement();
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && !modal.hidden) acknowledgeAnnouncement();
  });

  action.addEventListener('click', async () => {
    action.disabled = true;
    status.textContent = isSubscribed ? 'Desativando notificações...' : 'Solicitando permissão...';
    try {
      if (!('Notification' in window) || !('serviceWorker' in navigator) || !('PushManager' in window)) {
        throw new Error('Este navegador não oferece suporte a notificações push.');
      }
      const registration = await navigator.serviceWorker.ready;
      if (isSubscribed) {
        await api('/api/notifications/subscribe', { method: 'DELETE' });
        const existing = await registration.pushManager.getSubscription();
        if (existing) await existing.unsubscribe();
        status.textContent = 'Notificações desativadas neste dispositivo.';
        await refresh();
        return;
      }
      if (!config?.public_key) throw new Error('As notificações ainda não estão configuradas.');
      const permission = await Notification.requestPermission();
      if (permission !== 'granted') {
        throw new Error('Permissão não concedida. Você pode ativá-la nas configurações do navegador.');
      }
      let subscription = await registration.pushManager.getSubscription();
      if (!subscription) {
        subscription = await registration.pushManager.subscribe({
          userVisibleOnly: true,
          applicationServerKey: b64(config.public_key)
        });
      }
      await api('/api/notifications/subscribe', {
        method: 'POST',
        body: JSON.stringify(subscription.toJSON())
      });
      status.textContent = 'Notificações ativadas com sucesso.';
      await refresh();
    } catch (error) {
      status.textContent = error.message;
    } finally {
      action.disabled = false;
    }
  });

  // Recebe o Push diretamente do Service Worker mesmo com o chat já aberto.
  if ('serviceWorker' in navigator) {
    navigator.serviceWorker.addEventListener('message', event => {
      const data = event.data || {};
      if (data.type === 'ADA_ANNOUNCEMENT_PUSH' && data.id) {
        refresh({ showUnread: true, announcementId: data.id });
      }
    });
  }

  // Fallback para avisos enviados enquanto a página está em segundo plano
  // ou quando o navegador não entrega a mensagem ao documento aberto.
  window.setInterval(() => {
    if (!document.hidden && modal.hidden) refresh({ showUnread: true });
  }, 30000);

  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && modal.hidden) refresh({ showUnread: true });
  });

  init();
})();