# Mercado Pago Pix — ADA-M

A cobrança usa Pix dinâmico por conta, via `POST /v1/payments`. O webhook apenas inicia a conferência: o backend consulta `GET /v1/payments/{id}` no Mercado Pago e só registra `paid` quando status, moeda, valor, ID externo e referência correspondem ao pagamento criado pela ADA-M.

## Variáveis de ambiente no VPS

Configure no arquivo de ambiente protegido do serviço:

```env
MERCADOPAGO_ACCESS_TOKEN=TEST-...
MERCADOPAGO_WEBHOOK_SECRET=...
ADA_PUBLIC_BASE_URL=https://o00o.com.br
```

Nunca coloque credenciais no Git, frontend, logs ou mensagens. O token TEST é apenas para sandbox. Use um token de produção separado quando for habilitar cobranças reais.

## Webhook

Cadastre em Mercado Pago Developers a URL:

`https://o00o.com.br/api/webhooks/mercadopago`

Ative o tópico **Pagamentos (payment)** e configure a assinatura secreta. Armazene a assinatura em `MERCADOPAGO_WEBHOOK_SECRET`.

## Fluxo

1. Usuário autenticado solicita uma cobrança Pix individual de R$ 20,00.
2. ADA-M cria o pagamento com referência externa aleatória e idempotência.
3. Mercado Pago envia webhook; ADA-M valida HMAC e consulta o pagamento na API.
4. Apenas pagamentos aprovados, BRL, R$ 20,00 e vinculados ao ID/referência da ADA-M mudam para `paid`.
5. Administrador aprova manualmente no painel; somente então a assinatura mensal é ativada.

Pagamentos antigos baseados em comprovante permanecem registrados, mas não são considerados confirmação automática. A migração torna os campos de comprovante opcionais e amplia os estados para `paid`.

## Testes

Use credenciais de teste e usuários de teste do Mercado Pago. Não use a chave de produção para testes e não aprove manualmente pagamentos pendentes.
