# Integração SpiderFoot OSS

A ADA-M integra-se ao SpiderFoot OSS por meio dos endpoints JSON da interface web (/startscan, /scanstatus e /scaneventresults). A API deve permanecer acessível somente em loopback; não publique a porta 5001 na internet.

## Instalação no VPS Ubuntu 24.04

Execute como administrador, depois de revisar o diretório de destino:

```bash
apt update
apt install -y git python3-venv python3-dev build-essential libffi-dev libssl-dev
git clone https://github.com/smicallef/spiderfoot.git /opt/spiderfoot
python3 -m venv /opt/spiderfoot-venv
/opt/spiderfoot-venv/bin/pip install --upgrade pip wheel
/opt/spiderfoot-venv/bin/pip install -r /opt/spiderfoot/requirements.txt
install -d -o ada -g ada-app /var/lib/spiderfoot
```

Copie deploy/spiderfoot.service para /etc/systemd/system/spiderfoot.service e inicie:

```bash
systemctl daemon-reload
systemctl enable --now spiderfoot.service
systemctl status spiderfoot.service --no-pager
curl -fsS http://127.0.0.1:5001/
```

Se o usuário/grupo da ADA-M no servidor tiverem nomes diferentes de ada:ada-app, ajuste o unit file antes de iniciar. Não crie regra de firewall nem proxy público para a porta 5001.

## Habilitar na ADA-M

Adicione ao arquivo de ambiente carregado por ada-m.service:

```ini
SPIDERFOOT_ENABLED=true
SPIDERFOOT_URL=http://127.0.0.1:5001
SPIDERFOOT_SCAN_TIMEOUT=180
```

Depois reinicie a ADA-M:

```bash
systemctl restart ada-m.service
systemctl status ada-m.service --no-pager
```

## Uso no chat

Pedidos explícitos como “investigue o domínio example.com” ou “faça uma análise OSINT do IP público X” acionam o agente e a ferramenta spiderfoot_scan. O adaptador usa o perfil passive, aguarda o status final e devolve até 80 eventos ao modelo. O painel completo do SpiderFoot permanece disponível apenas em http://127.0.0.1:5001 no próprio VPS/túnel administrativo.

A integração não remove autenticação, limites de execução, validação de alvo ou proteções de rede. Ela aceita somente domínios públicos e IPs públicos individuais; não aceita URLs com caminhos, portas, CIDRs, loopback ou endereços privados. O SpiderFoot pode consultar serviços externos e algumas fontes exigem chaves de API.
