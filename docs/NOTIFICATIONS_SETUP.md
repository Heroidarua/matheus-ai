# Configuração da Central de Avisos da ADA-M

A central usa o PostgreSQL já utilizado pela aplicação e o Web Push padrão do navegador. Não requer serviço comercial externo.

## Variáveis necessárias no ambiente do serviço

- `ADA_ADMIN_PASSWORD`: senha forte e exclusiva para acessar `/api/admin/notifications`.
- `VAPID_PRIVATE_KEY`: chave privada gerada localmente; nunca publique nem envie ao navegador.
- `VAPID_PUBLIC_KEY`: chave pública correspondente, entregue aos navegadores.
- `VAPID_CLAIMS_EMAIL`: contato VAPID, por exemplo `mailto:admin@o00o.com.br`.
- `DATABASE_URL`: PostgreSQL persistente já usado pela ADA-M.

## Gerar as chaves

No repositório, execute:

```bash
python scripts/generate_vapid_keys.py
```

Cadastre os três valores VAPID no ambiente do serviço e defina uma senha administrativa forte. Não coloque a chave privada no Git, no frontend ou em mensagens públicas.

## Acesso

- Central administrativa: `https://o00o.com.br/api/admin/notifications`
- Os usuários ativam os avisos pelo ícone de sino exibido na ADA-M.
- O navegador solicita permissão explicitamente; sem autorização não há inscrição.
- A entrega depende do suporte do navegador/sistema operacional e de conexão com o serviço push.

## Deploy

Depois de configurar as variáveis no ambiente do serviço, atualize e reinicie a ADA-M conforme o procedimento normal do VPS. Confirme primeiro `/health`, depois teste a inscrição em um Android e envie um aviso de teste.

## Segurança e limites

- O painel exige sessão administrativa autenticada.
- Inscrições ficam associadas à sessão do usuário.
- Endpoints push são limitados a provedores conhecidos para reduzir risco de SSRF.
- Links de notificações aceitam somente caminhos internos da ADA-M.
- Respostas 404/410 removem inscrições expiradas.
- A tabela de avisos registra os totais de envio e falhas.
