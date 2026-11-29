(() => {
  'use strict';
  const API = '/api/dev-agent';
  const byId = id => document.getElementById(id);
  const request = async (url, options = {}) => {
    const response = await fetch(url, { credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, ...options });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.detail || ('Falha HTTP ' + response.status));
    return payload;
  };
  const projectId = () => window.__adaDevAgentProjectContext?.id || '';
  let panel;
  function status(message, error = false) {
    const label = byId('ada-preview-status');
    const loading = byId('ada-preview-loading');
    if (label) label.textContent = message;
    if (loading && error) { loading.hidden = false; loading.textContent = message; }
  }
  function reload() {
    const frame = byId('ada-preview-frame');
    if (!frame || !frame.src) return;
    const url = new URL(frame.src, location.href);
    url.searchParams.set('v', String(Date.now()));
    frame.src = url.toString();
  }
  function viewport(mode) {
    byId('ada-preview-frame').classList.toggle('mobile', mode === 'mobile');
    byId('ada-preview-desktop').classList.toggle('active', mode === 'desktop');
    byId('ada-preview-mobile').classList.toggle('active', mode === 'mobile');
  }
  function ensurePanel() {
    if (panel) return;
    panel = document.createElement('section');
    panel.id = 'ada-dev-preview-panel';
    panel.className = 'ada-dev-preview-panel';
    panel.hidden = true;
    panel.innerHTML = '<header class="ada-preview-toolbar"><div class="ada-preview-heading"><span class="ada-preview-live-dot"></span><strong>PREVIEW AO VIVO</strong><small id="ada-preview-status">Aguardando servidor</small></div><div class="ada-preview-actions"><button type="button" id="ada-preview-desktop" class="active">Desktop</button><button type="button" id="ada-preview-mobile">Mobile</button><button type="button" id="ada-preview-refresh" title="Atualizar">↻</button><button type="button" id="ada-preview-fullscreen" title="Tela cheia">⛶</button><button type="button" id="ada-preview-close" title="Ocultar">×</button></div></header><div class="ada-preview-stage"><div class="ada-preview-loading" id="ada-preview-loading">Inicie o preview para visualizar seu projeto.</div><iframe id="ada-preview-frame" title="Preview do projeto em desenvolvimento" sandbox="allow-scripts allow-forms allow-modals allow-downloads" referrerpolicy="no-referrer"></iframe></div><footer class="ada-preview-footer"><button type="button" id="ada-preview-start">Iniciar preview</button><button type="button" id="ada-preview-stop" class="secondary" disabled>Encerrar</button><span>Servidor privado · porta interna 4173</span></footer>';
    document.body.appendChild(panel);
    byId('ada-preview-close').addEventListener('click', () => { panel.hidden = true; });
    byId('ada-preview-start').addEventListener('click', start);
    byId('ada-preview-stop').addEventListener('click', stop);
    byId('ada-preview-refresh').addEventListener('click', reload);
    byId('ada-preview-desktop').addEventListener('click', () => viewport('desktop'));
    byId('ada-preview-mobile').addEventListener('click', () => viewport('mobile'));
    byId('ada-preview-fullscreen').addEventListener('click', () => panel.requestFullscreen?.().catch(() => {}));
  }
  async function start() {
    const id = projectId(); if (!id) return;
    const button = byId('ada-preview-start'); button.disabled = true; button.textContent = 'Iniciando…';
    status('Preparando servidor do projeto…');
    try {
      const result = await request(API + '/projects/' + encodeURIComponent(id) + '/preview/start', { method: 'POST', body: '{}' });
      byId('ada-preview-frame').src = result.preview_url + '?v=' + Date.now();
      byId('ada-preview-loading').hidden = true; byId('ada-preview-stop').disabled = false;
      status('Online · ' + (result.framework || 'servidor local'));
    } catch (error) { status(error.message, true); }
    finally { button.disabled = false; button.textContent = 'Iniciar preview'; }
  }
  async function stop() {
    const id = projectId(); if (!id) return;
    try {
      await request(API + '/projects/' + encodeURIComponent(id) + '/preview/stop', { method: 'POST', body: '{}' });
      byId('ada-preview-frame').removeAttribute('src'); byId('ada-preview-stop').disabled = true;
      byId('ada-preview-loading').hidden = false; byId('ada-preview-loading').textContent = 'Preview encerrado.'; status('Preview encerrado');
    } catch (error) { status(error.message, true); }
  }
  window.__adaDevAgentPreviewShow = () => {
    ensurePanel(); panel.hidden = false;
    const id = projectId(); if (!id) return;
    request(API + '/projects/' + encodeURIComponent(id) + '/preview/status').then(result => {
      if (result.running) {
        byId('ada-preview-frame').src = result.preview_url + '?v=' + Date.now();
        byId('ada-preview-loading').hidden = true; byId('ada-preview-stop').disabled = false;
        status('Online · ' + (result.framework || 'servidor local'));
      }
    }).catch(error => status(error.message, true));
  };
  window.__adaDevAgentPreviewReload = () => {
    const id = projectId();
    if (!id) return;
    ensurePanel();
    panel.hidden = false;
    request(API + '/projects/' + encodeURIComponent(id) + '/preview/status').then(result => {
      if (result.running && result.preview_url) {
        byId('ada-preview-frame').src = result.preview_url + '?v=' + Date.now();
        byId('ada-preview-loading').hidden = true;
        byId('ada-preview-stop').disabled = false;
        status('Online · ' + (result.framework || 'servidor local'));
      } else {
        start();
      }
    }).catch(error => status(error.message, true));
  };
  function install() {
    const composer = document.querySelector('.composer-shell');
    if (composer && !document.getElementById('ada-dev-preview-launch')) {
      const button = document.createElement('button'); button.type = 'button';
      button.id = 'ada-dev-preview-launch'; button.className = 'ada-dev-preview-launch';
      button.textContent = '◫ Abrir preview do projeto'; button.hidden = true;
      button.addEventListener('click', () => window.__adaDevAgentPreviewShow?.()); composer.appendChild(button);
      const toggle = document.getElementById('ada-dev-agent-toggle');
      if (toggle) {
        const observer = new MutationObserver(() => { button.hidden = toggle.hidden; });
        observer.observe(toggle, { attributes: true, attributeFilter: ['hidden'] });
        button.hidden = toggle.hidden;
        toggle.addEventListener('click', () => {
          const id = projectId();
          if (id) request(API + '/projects/' + encodeURIComponent(id) + '/preview/stop', { method: 'POST', body: '{}' }).catch(() => {});
        }, true);
      }
    }
  }
  window.addEventListener('pagehide', () => {
    const id = projectId();
    if (id && navigator.sendBeacon) navigator.sendBeacon(API + '/projects/' + encodeURIComponent(id) + '/preview/stop', new Blob(['{}'], { type: 'application/json' }));
  });
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', install); else install();
})();