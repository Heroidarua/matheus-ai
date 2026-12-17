# Stripe — configuração de produção da ADA-M

## Fluxo implementado

- Checkout hospedado do Stripe para a assinatura de R$ 20,00 / 30 dias.
- Pix deve estar habilitado na conta Stripe e disponível para Checkout em BRL.
- O webhook confirma o pagamento no servidor.
- Pagamento confirmado fica em **Pago — aguardando sua aprovação**.
- Somente a ação manual no painel ADM cria a assinatura ativa por 30 dias.
- O monitor Android consulta os pagamentos Stripe e notifica quando um pagamento é confirmado, aprovado, rejeitado ou falha.

## Variáveis privadas no VPS

Configure no ambiente do serviço `ada-m.service` (arquivo EnvironmentFile privado, com permissão restrita):

```ini
ADA_PUBLIC_URL=https://o00o.com.br
STRIPE_SECRET_KEY=sk_live_COLOQUE_A_CHAVE_SECRETA
STRIPE_WEBHOOK_SECRET=whsec_COLOQUE_O_SEGREDO_DO_WEBHOOK
```

Não coloque essas variáveis no Git, em arquivos estáticos, no APK ou em mensagens. A chave publicável e o ID da conta não são necessários para o Checkout hospedado implementado aqui; a chave secreta permanece somente no backend.

## Painel Stripe

1. Em Configurações → Formas de pagamento, habilite Pix para a conta.
2. Em Desenvolvedores → Webhooks, adicione o endpoint:
   `https://o00o.com.br/api/stripe/webhook`
3. Selecione os eventos:
   - `checkout.session.completed`
   - `checkout.session.async_payment_succeeded`
   - `checkout.session.async_payment_failed`
   - `checkout.session.expired`
4. Copie o segredo de assinatura do endpoint (`whsec_...`) para `STRIPE_WEBHOOK_SECRET`.
5. Confirme que a conta Stripe está em produção e habilitada para receber Pix em BRL.

## Publicação segura

Após configurar as variáveis no VPS, reinicie `ada-m.service`. Não remova nem apague registros históricos do fluxo Pix antigo: eles permanecem no banco para auditoria, mas as rotas antigas deixam de ser registradas pela aplicação.

## Observações

- Pix pela Stripe no Brasil é pagamento avulso; não é Pix Automático recorrente. A renovação mensal exige novo checkout.
- A URL de sucesso do Checkout não libera acesso. A confirmação válida vem exclusivamente do webhook assinado.
- A chave publicável `pk_live_...` não é usada no Checkout hospedado. Não há motivo para expô-la na interface.
- O código não muda variáveis do VPS nem ativa a cobrança até a implantação e configuração do webhook.
