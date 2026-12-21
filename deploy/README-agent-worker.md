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

Não habilite o serviço antes de a API de enfileiramento e a interface de
acompanhamento estarem integradas. Jobs antigos com status `running` não são
capturados pelo worker; somente a fila `queued` é consumida.
