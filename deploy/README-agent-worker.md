# ADA-M background worker

O worker é um processo separado do servidor HTTP. Ele consome somente jobs
explicitamente inseridos em `ada_m_agent_jobs` com status `queued`.

## Pré-requisitos

- Mesmo checkout e ambiente virtual usados pela ADA-M.
- `DATABASE_URL` apontando para PostgreSQL persistente.
- Configuração do provedor de modelo presente no `.env`.
- Executor/browser habilitados conforme as ferramentas que a tarefa exigir.

## Instalação na VPS

Este arquivo é uma unidade versionada; não é instalado automaticamente pelo
deploy da aplicação. Depois de revisar e aprovar a branch:

```bash
sudo install -o root -g root -m 0644 deploy/ada-agent-worker.service /etc/systemd/system/ada-agent-worker.service
sudo systemctl daemon-reload
sudo systemctl enable --now ada-agent-worker.service
sudo systemctl status ada-agent-worker.service --no-pager
```

Logs:

```bash
journalctl -u ada-agent-worker.service -f
```

O modo **Agente** da interface enfileira tarefas por `/api/agent/jobs`, consulta
seu estado e permite solicitar cancelamento. A API também oferece retomada e
reconciliação explícita de ações com resultado incerto. Jobs antigos com status
`running` não são capturados pelo worker; somente a fila `queued` é consumida.

## Endpoints autenticados

- `POST /api/agent/jobs` — cria uma tarefa `queued`.
- `GET /api/agent/jobs/{id}` — consulta estado, eventos, arquivos e checkpoint.
- `POST /api/agent/jobs/{id}/cancel` — solicita cancelamento cooperativo.
- `POST /api/agent/jobs/{id}/resume` — retoma tarefa pausada ou com orçamento esgotado, sem ferramenta pendente.
- `POST /api/agent/jobs/resume-latest` — retoma ou acompanha a última tarefa ativa ao receber `continuar` no chat.
- `POST /api/agent/jobs/{id}/reconcile` — exige confirmação explícita do usuário antes de liberar uma ação de resultado incerto.

O worker usa o ID estável da sessão como proprietário, reconstrói o Chromium a
partir do ID da conversa e usa o executor privado da VPS. Não recebe cookies,
objetos `Request` ou chaves de provedor nos checkpoints. Geração de imagem fica
fora do worker até existir um canal de entrega de imagem em segundo plano.
