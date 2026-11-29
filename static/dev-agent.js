(() => {
  'use strict';
  const API = '/api/dev-agent';
  const state = { projects: [], selected: null };
  const byId = id => document.getElementById(id);
  const request = async (url, options = {}) => {
    const response = await fetch(url, {
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
      ...options
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.detail || ('Falha HTTP ' + response.status));
    return payload;
  };
  const escapeHtml = value => String(value ?? '').replace(/[&<>"']/g, ch => ({
    '&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'
  }[ch]));
  function ensureDialog() {
    if (byId('ada-dev-agent-dialog')) return;
    const dialog = document.createElement('dialog');
    dialog.id = 'ada-dev-agent-dialog';
    dialog.className = 'ada-dev-dialog';
    dialog.innerHTML =
      '<div class="ada-dev-head">' +
        '<div><div class="ada-dev-eyebrow">AMBIENTE DE DESENVOLVIMENTO</div><h2>ADA-M Dev Agent</h2><p>Crie projetos, programe, execute testes e acompanhe o trabalho no chat.</p></div>' +
        '<button type="button" class="ada-dev-close" id="ada-dev-close" aria-label="Fechar">×</button>' +
      '</div>' +
      '<div class="ada-dev-status" id="ada-dev-status" role="status">Verificando executor da VPS…</div>' +
      '<section class="ada-dev-section"><div class="ada-dev-section-title">Seus projetos</div>' +
        '<div id="ada-dev-project-list" class="ada-dev-project-list"><div class="ada-dev-muted">Carregando projetos…</div></div>' +
      '</section>' +
      '<form id="ada-dev-create-form" class="ada-dev-create">' +
        '<div class="ada-dev-section-title">Criar projeto</div>' +
        '<label>Nome do projeto<input id="ada-dev-name" required minlength="2" maxlength="80" placeholder="Meu aplicativo"></label>' +
        '<label>Descrição<textarea id="ada-dev-description" maxlength="500" rows="2" placeholder="O que vamos construir?"></textarea></label>' +
        '<label>Repositório público (opcional)<input id="ada-dev-repository" type="url" placeholder="https://github.com/usuario/projeto"></label>' +
        '<button class="ada-dev-secondary" type="submit" id="ada-dev-create">Criar workspace</button>' +
      '</form>' +
      '<div class="ada-dev-footer"><button type="button" class="ada-dev-secondary" id="ada-dev-refresh">Atualizar projetos</button>' +
        '<button type="button" class="ada-dev-primary" id="ada-dev-activate" disabled>Ativar modo Desenvolvedor</button></div>' +
      '<div class="ada-dev-note">Execução automática em workspace separado. Comandos administrativos e publicação em produção permanecem fora do escopo automático.</div>';
    document.body.appendChild(dialog);
    byId('ada-dev-close').addEventListener('click', () => dialog.close());
    byId('ada-dev-refresh').addEventListener('click', refresh);
    byId('ada-dev-create-form').addEventListener('submit', createProject);
    byId('ada-dev-activate').addEventListener('click', activate);
    dialog.addEventListener('click', event => { if (event.target === dialog) dialog.close(); });
  }
  function renderProjects() {
    const list = byId('ada-dev-project-list');
    if (!state.projects.length) {
      list.innerHTML = '<div class="ada-dev-muted">Nenhum projeto criado. Crie um workspace para começar.</div>';
      byId('ada-dev-activate').disabled = true;
      return;
    }
    list.innerHTML = state.projects.map(project =>
      '<div class="ada-dev-project-row">' +
        '<button type="button" class="ada-dev-project ' + (state.selected?.id === project.id ? 'selected' : '') +
        '" data-project-id="' + escapeHtml(project.id) + '">' +
        '<span class="ada-dev-project-icon">⌘</span><span class="ada-dev-project-copy"><strong>' +
        escapeHtml(project.name) + '</strong><small>' + escapeHtml(project.description || project.slug) +
        '</small></span><span class="ada-dev-check">' + (state.selected?.id === project.id ? '✓' : '') +
        '</span></button>' +
        '<button type="button" class="ada-dev-project-delete" data-delete-project-id="' + escapeHtml(project.id) +
        '" aria-label="Excluir projeto ' + escapeHtml(project.name) + '" title="Excluir projeto e todos os seus arquivos">🗑</button>' +
      '</div>'
    ).join('');
    list.querySelectorAll('[data-project-id]').forEach(button => button.addEventListener('click', () => {
      state.selected = state.projects.find(project => project.id === button.dataset.projectId) || null;
      renderProjects();
    }));
    list.querySelectorAll('[data-delete-project-id]').forEach(button => button.addEventListener('click', () => {
      deleteProject(button.dataset.deleteProjectId, button);
    }));
    byId('ada-dev-activate').disabled = !state.selected;
  }
  async function deleteProject(projectId, button) {
    const project = state.projects.find(item => item.id === projectId);
    if (!project) return;
    const confirmed = window.confirm(
      'Excluir permanentemente "' + project.name + '"?\n\nTodos os arquivos e pastas desse projeto serão apagados da VPS. Esta ação não pode ser desfeita.'
    );
    if (!confirmed) return;
    button.disabled = true;
    button.textContent = '…';
    try {
      await request(API + '/projects/' + encodeURIComponent(projectId), { method: 'DELETE' });
      if (window.__adaDevAgentProjectContext?.id === projectId) deactivate();
      if (state.selected?.id === projectId) state.selected = null;
      await refresh();
      byId('ada-dev-status').textContent = 'Projeto e arquivos excluídos permanentemente.';
    } catch (error) {
      byId('ada-dev-status').textContent = error.message;
      button.disabled = false;
      button.textContent = '🗑';
    }
  }
  async function refresh() {
    byId('ada-dev-status').textContent = 'Verificando serviços…';
    try {
      const results = await Promise.all([request(API + '/status'), request(API + '/projects')]);
      const status = results[0], projects = results[1];
      byId('ada-dev-status').textContent = status.ready
        ? '● Executor VPS conectado · Gemma 4 31B pelo chat · Workspaces isolados'
        : 'Executor VPS indisponível. Verifique a configuração do ADA Executor.';
      byId('ada-dev-status').classList.toggle('ready', Boolean(status.ready));
      state.projects = projects.projects || [];
      if (state.selected) state.selected = state.projects.find(p => p.id === state.selected.id) || null;
      if (!state.selected && state.projects.length) state.selected = state.projects[0];
      renderProjects();
      byId('ada-dev-activate').disabled = !status.ready || !state.selected;
    } catch (error) {
      byId('ada-dev-status').textContent = error.message;
      byId('ada-dev-status').classList.remove('ready');
    }
  }
  async function createProject(event) {
    event.preventDefault();
    const button = byId('ada-dev-create');
    button.disabled = true;
    button.textContent = 'Preparando workspace…';
    try {
      const created = await request(API + '/projects', {
        method: 'POST',
        body: JSON.stringify({
          name: byId('ada-dev-name').value.trim(),
          description: byId('ada-dev-description').value.trim(),
          repository_url: byId('ada-dev-repository').value.trim() || null
        })
      });
      byId('ada-dev-create-form').reset();
      state.selected = created.project;
      await refresh();
      state.selected = state.projects.find(p => p.id === created.project.id) || created.project;
      renderProjects();
      byId('ada-dev-status').textContent = 'Workspace criado e inicializado com Git.';
    } catch (error) {
      byId('ada-dev-status').textContent = error.message;
    } finally {
      button.disabled = false;
      button.textContent = 'Criar workspace';
    }
  }
  function activate() {
    if (!state.selected) return;
    window.__adaDevAgentProjectContext = {
      id: state.selected.id, name: state.selected.name,
      path: state.selected.workspace_path, repository_url: state.selected.repository_url || null
    };
    if (typeof window.__adaSetDevAgentMode === 'function') window.__adaSetDevAgentMode(true);
    byId('prompt').placeholder = 'Descreva o que a ADA-M deve desenvolver…';
    byId('ada-dev-agent-toggle').hidden = false;
    byId('ada-dev-agent-toggle').textContent = 'Desativar modo Desenvolvedor · ' + state.selected.name;
    byId('ada-dev-agent-close-project').hidden = false;
    byId('ada-dev-agent-dialog').close();
    byId('prompt').focus();
  }
  function deactivate() {
    window.__adaDevAgentProjectContext = null;
    if (typeof window.__adaSetDevAgentMode === 'function') window.__adaSetDevAgentMode(false);
    byId('prompt').placeholder = 'Escreva sua mensagem...';
    byId('ada-dev-agent-toggle').hidden = true;
    byId('ada-dev-agent-close-project').hidden = true;
    state.selected = null;
    renderProjects();
  }
  function install() {
    ensureDialog();
    const tools = document.querySelector('.primary-tools');
    if (tools && !byId('ada-dev-agent-button')) {
      const button = document.createElement('button');
      button.type = 'button';
      button.id = 'ada-dev-agent-button';
      button.className = 'tool-btn ada-dev-launch';
      button.innerHTML = '<span>⌘</span>Desenvolvedor';
      button.addEventListener('click', async () => {
        byId('ada-dev-agent-dialog').showModal();
        await refresh();
      });
      tools.appendChild(button);
    }
    const composer = document.querySelector('.composer-shell');
    if (composer && !byId('ada-dev-agent-toggle')) {
      const toggle = document.createElement('button');
      toggle.type = 'button';
      toggle.id = 'ada-dev-agent-toggle';
      toggle.className = 'ada-dev-mode-toggle';
      toggle.textContent = 'Desativar modo Desenvolvedor';
      toggle.hidden = true;
      toggle.addEventListener('click', deactivate);
      composer.appendChild(toggle);
      const closeProject = document.createElement('button');
      closeProject.type = 'button';
      closeProject.id = 'ada-dev-agent-close-project';
      closeProject.className = 'ada-dev-project-close';
      closeProject.textContent = '×';
      closeProject.setAttribute('aria-label', 'Encerrar projeto atual');
      closeProject.title = 'Encerrar projeto atual (não apaga os arquivos)';
      closeProject.hidden = true;
      closeProject.addEventListener('click', deactivate);
      composer.appendChild(closeProject);
    }
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', install);
  else install();
})();
