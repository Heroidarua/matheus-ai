(() => {
  'use strict';

  // O prompt só aparece quando o navegador confirma que a instalação está disponível.
  // Não altera login, sessão, armazenamento, API ou o fluxo normal do site.
  let installPrompt = null;
  let button = null;

  function removeButton() {
    if (button) button.remove();
    button = null;
  }

  function createButton() {
    if (button || window.matchMedia('(display-mode: standalone)').matches) return;
    button = document.createElement('button');
    button.type = 'button';
    button.textContent = 'Instalar ADA-M';
    button.setAttribute('aria-label', 'Instalar ADA-M neste dispositivo');
    button.style.cssText = [
      'position:fixed',
      'right:16px',
      'bottom:calc(16px + env(safe-area-inset-bottom, 0px))',
      'z-index:9999',
      'padding:11px 16px',
      'border:1px solid var(--border, #777)',
      'border-radius:999px',
      'background:var(--panel, #222)',
      'color:var(--text, #fff)',
      'font:600 13px/1.2 system-ui,sans-serif',
      'box-shadow:0 4px 18px rgba(0,0,0,.22)',
      'cursor:pointer'
    ].join(';');

    button.addEventListener('click', async () => {
      if (!installPrompt) return;
      button.disabled = true;
      try {
        await installPrompt.prompt();
        const choice = await installPrompt.userChoice;
        if (choice && choice.outcome === 'accepted') removeButton();
      } catch (error) {
        console.warn('Não foi possível abrir a instalação da ADA-M:', error);
      } finally {
        installPrompt = null;
        if (button) button.disabled = false;
      }
    });
    document.body.appendChild(button);
  }

  window.addEventListener('beforeinstallprompt', event => {
    event.preventDefault();
    installPrompt = event;
    createButton();
  });

  window.addEventListener('appinstalled', () => {
    installPrompt = null;
    removeButton();
  });

  // Em instalações já existentes, não exibe convite redundante.
  if (window.matchMedia('(display-mode: standalone)').matches) removeButton();
})();
