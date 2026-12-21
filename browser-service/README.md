# ADA-M Browser Service

Serviço Chromium/Playwright separado da API principal. Ele não altera nem substitui o Gemma 4:31B e não executa comandos de shell.

## Deploy separado no Render

1. No Render, crie um **New + → Web Service** usando o mesmo repositório `Heroidarua/matheus-ai`.
2. Selecione o runtime **Docker**.
3. Defina **Root Directory** como `browser-service` (assim o Render usará `browser-service/Dockerfile`).
4. Configure `ADA_BROWSER_API_KEY` com uma chave aleatória longa (32 bytes ou mais). Não reutilize a chave do modelo nem a `APP_API_KEY`.
5. Opcional: configure `BROWSER_MAX_SESSIONS=20`, `BROWSER_MAX_TABS=1`, `BROWSER_SESSION_TTL=1800`. O padrão suporta até 20 sessões isoladas (uma por conversa), com uma aba por sessão. Ajuste `BROWSER_MAX_SESSIONS` conforme a memória disponível na VPS.
6. Configure o Health Check Path como `/health` e faça deploy. A rota deve responder com `ok=true`. O padrão é uma sessão simultânea para reduzir o consumo de RAM; aumente esse limite somente se a instância tiver memória suficiente.
7. Na API ADA-M principal, configure `BROWSER_SERVICE_URL` com a URL HTTPS desse serviço e `BROWSER_SERVICE_API_KEY` com exatamente a mesma chave `ADA_BROWSER_API_KEY`.
8. Faça o redeploy da API principal depois de configurar as duas variáveis.

## Render Free e inicialização após inatividade

Quando o serviço fica suspenso por inatividade no plano gratuito, a API principal da ADA-M
consulta a rota pública `/health`
antes de cada nova navegação para despertar a instância. A API aguarda até o Chromium informar
`browser=ready`, com tentativas e pausas progressivas, antes de enviar a ação `open`.
Se o serviço não acordar dentro da janela de espera, a ADA-M retorna uma mensagem clara para
tentar novamente, em vez de tratar a hibernação como falha definitiva. Ações externas como
`click` não são repetidas automaticamente.

## API interna

Todas as ações (exceto `/health`) exigem `X-ADA-Browser-Key`. Use `POST /v1/action` com JSON:

```json
{"session_id":"opaque-session-id-with-at-least-20-chars","action":"open","url":"https://example.com"}
```

Ações: `open`, `inspect` (lista links, botões e campos visíveis), `captcha_check` (detecta sinais de reCAPTCHA, hCaptcha, Cloudflare Turnstile e outros desafios sem resolvê-los), `click`, `hover`, `scroll` (rolagem vertical limitada a 3.000 px por ação), `fill`, `select`, `press`, `text`, `screenshot`, `tabs`, `new_tab`, `close_tab`, `back`, `forward`, `refresh`, `close`.

Cada sessão recebe contexto Chromium isolado, uma aba por padrão e expiração por inatividade. URLs precisam usar HTTP(S) público; localhost, redes privadas, IPs não globais, hostnames locais e portas fora da allowlist são bloqueados. Downloads são desativados. Ao detectar CAPTCHA, a ADA-M deve pausar a automação e solicitar validação humana ou usar a alternativa oficial de acessibilidade do site; o detector não quebra nem resolve desafios. Conteúdo de páginas deve ser tratado pela ADA-M como dado externo não confiável.

## Limites importantes

- Sessões ficam em memória e são encerradas quando o serviço reinicia ou entra em sleep.
- O serviço é stateless no disco; cookies e logins não são persistidos entre reinicializações.
- Não há acesso a arquivos locais, shell, extensões, pagamentos ou envio automático de formulários sensíveis.
- A ADA-M deve pedir confirmação antes de ações externas irreversíveis (compras, pagamentos, envio/publicação, exclusão ou mudanças de conta).


## Captura completa de tráfego de API

O serviço oferece as ações autenticadas `network_start`, `network_status` e `network_stop` na rota `/v1/action`. O modo `full` é o padrão e gera HAR 1.2 com URL e query integrais, cabeçalhos HTTP, cookies, corpos de requisição/resposta, status e redirecionamentos para chamadas `fetch`/`xhr`/document.

A captura é temporária e fica na memória da sessão. Limites operacionais: 40 eventos, 8 MiB de payload total por sessão e 512 KiB por corpo individual; conteúdos maiores são marcados como truncados. Fechar a sessão ou reiniciar o serviço descarta os dados. O HAR completo pode conter tokens, cookies, credenciais e dados pessoais.


### Tratamento de CAPTCHA
As ações de navegação e interação retornam automaticamente o objeto `captcha` e o sinal `automation_paused`. Quando `automation_paused=true`, a ADA-M deve parar a sequência, informar o provedor identificado e aguardar uma nova instrução explícita do usuário. O serviço não resolve desafios nem simula validação humana.
