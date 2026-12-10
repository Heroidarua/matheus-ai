# Integração SpiderFoot OSS

A ADA-M integra-se ao SpiderFoot OSS por meio dos endpoints JSON da interface web (/startscan, /scanstatus e /scaneventresults). A API deve permanecer acessível somente em loopback; não publique a porta 5001 na internet. A comunicação usa HTTP Digest, com credenciais próprias para a ADA-M.

## Instalação no VPS Ubuntu 24.04

Execute como administrador, depois de revisar o diretório de destino:

```bash
apt update
apt install -y git python3-venv python3-dev build-essential libffi-dev libssl-dev
git clone https://github.com/smicallef/spiderfoot.git /opt/spiderfoot
python3 -m venv /opt/spiderfoot-venv
/opt/spiderfoot-venv/bin/pip install --upgrade pip wheel
/opt/spiderfoot-venv/bin/pip install -r /opt/spiderfoot/requirements.txt
install -d -o ada -g ada-app -m 750 /var/lib/spiderfoot/.spiderfoot
```

Copie deploy/spiderfoot.service para /etc/systemd/system/spiderfoot.service e inicie:

```bash
systemctl daemon-reload
systemctl enable --now spiderfoot.service
systemctl status spiderfoot.service --no-pager
curl -fsS http://127.0.0.1:5001/
```

Se o usuário/grupo da ADA-M no servidor tiverem nomes diferentes de ada:ada-app, ajuste o unit file antes de iniciar. Não crie regra de firewall nem proxy público para a porta 5001.

## Configurar autenticação Digest

Gere uma senha aleatória e grave-a no arquivo de autenticação do SpiderFoot e no arquivo de ambiente da ADA-M. O exemplo abaixo não imprime a senha:

```bash
SPIDERFOOT_PASS="$(openssl rand -hex 32)"
printf 'ada-m:%s\n' "$SPIDERFOOT_PASS" > /var/lib/spiderfoot/.spiderfoot/passwd
chown ada:ada-app /var/lib/spiderfoot/.spiderfoot/passwd
chmod 640 /var/lib/spiderfoot/.spiderfoot/passwd

umask 077
{
  printf 'SPIDERFOOT_ENABLED=true\n'
  printf 'SPIDERFOOT_URL=http://127.0.0.1:5001\n'
  printf 'SPIDERFOOT_SCAN_TIMEOUT=180\n'
  printf 'SPIDERFOOT_USERNAME=ada-m\n'
  printf 'SPIDERFOOT_PASSWORD=%s\n' "$SPIDERFOOT_PASS"
} > /etc/ada-m-spiderfoot.env
chown root:ada-app /etc/ada-m-spiderfoot.env
chmod 640 /etc/ada-m-spiderfoot.env
unset SPIDERFOOT_PASS
```

O serviço SpiderFoot lê o arquivo `passwd` e ativa HTTP Digest. O processo ADA-M lê o arquivo de ambiente, que deve ser incluído na unidade systemd da ADA-M com `EnvironmentFile=/etc/ada-m-spiderfoot.env`. Confirme primeiro o usuário e os arquivos de ambiente reais da unidade `ada-m.service`; não substitua nem exponha outras variáveis existentes.

## Habilitar na ADA-M

Adicione `EnvironmentFile=/etc/ada-m-spiderfoot.env` como uma diretiva adicional na seção `[Service]` da unidade ADA-M (por exemplo, em um drop-in criado com `systemctl edit ada-m.service`). Não duplique as variáveis de credencial em outro arquivo. Depois de conferir a unidade e testar a autenticação, reinicie a ADA-M:

```bash
systemctl daemon-reload
systemctl restart ada-m.service
systemctl status ada-m.service --no-pager
```

## Uso no chat

Pedidos explícitos como “investigue o domínio example.com” ou “faça uma análise OSINT do IP público X” acionam o agente e a ferramenta spiderfoot_scan. O adaptador usa HTTP Digest, perfil passive, aguarda o status final e devolve até 80 eventos ao modelo. O painel completo do SpiderFoot permanece disponível apenas em http://127.0.0.1:5001 no próprio VPS/túnel administrativo.

A integração não remove autenticação, limites de execução, validação de alvo ou proteções de rede. Ela aceita somente domínios públicos e IPs públicos individuais; não aceita URLs com caminhos, portas, CIDRs, loopback ou endereços privados. O SpiderFoot pode consultar serviços externos e algumas fontes exigem chaves de API.
