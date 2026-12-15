# Mercado Pago Checkout Pro — ADA-M

A ADA-M cria um checkout individual de R$ 20,00 por conta usando a API de Preferências do Checkout Pro (POST /checkout/preferences). O comprador é redirecionado ao ambiente seguro do Mercado Pago e pode escolher Pix, cartão ou outro meio habilitado na conta.

## Variáveis de ambiente no VPS

Configure no arquivo de ambiente protegido do serviço:

```env
MERCADOPAGO_ACCESS_TOKEN=APP_USR-...
MERCADOPAGO_WEBHOOK_SECRET=...
ADA_PUBLIC_BASE_URL=https://o00o.com.br
```

Nunca coloque credenciais no Git, frontend, logs ou mensagens. O token de teste só funciona no ambiente de teste; use credenciais de produção separadas para cobrar usuários reais.

## Webhook

Configure a URL HTTPS:

https://o00o.com.br/api/webhooks/mercadopago

Na aplicação Mercado Pago, ative o evento **Pagamentos (payment)** para o ambiente correspondente e copie a assinatura secreta para MERCADOPAGO_WEBHOOK_SECRET. A preferência também inclui notification_url.

## Fluxo

1. Usuário autenticado solicita o checkout individual.
2. ADA-M cria uma preferência com item fixo de R$ 20,00, e-mail do usuário e referência externa aleatória.
3. O navegador redireciona o usuário para init_point do Mercado Pago.
4. Mercado Pago envia o webhook; ADA-M valida a assinatura e consulta GET /v1/payments/{id}.
5. Apenas pagamentos aprovados, em BRL, no valor exato de R$ 20,00 e associados à referência externa de uma cobrança pendente mudam para paid.
6. O administrador aprova manualmente no painel; somente então a assinatura mensal é ativada por 30 dias.

O retorno do navegador ao site não é considerado prova de pagamento. A aprovação depende exclusivamente da consulta servidor-a-servidor ao Mercado Pago.

## Testes

Use Access Token de teste e usuários de teste do Mercado Pago. Configure também a URL de webhook no ambiente de teste. Não use credenciais de produção em testes e não aprove pagamentos pendentes.
