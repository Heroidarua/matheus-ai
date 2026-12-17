# Stripe — configuração de produção da ADA-M

## Fluxo automático

- Checkout hospedado do Stripe para R$ 20,00 por 30 dias.
- Pix deve estar habilitado na conta Stripe e disponível para Checkout em BRL.
- O backend valida a assinatura do webhook, ambiente de produção, modo de pagamento, conta, valor e moeda.
- Quando o Stripe confirma que o pagamento foi efetivamente pago, a ADA-M ativa automaticamente uma assinatura de 30 dias.
- Eventos repetidos da mesma sessão não criam dias extras.
- O painel ADM e o APK monitor acompanham pagamentos e novas assinaturas.
- O administrador mantém controle para suspender uma conta ou bloquear globalmente o chat.

## Variáveis privadas no VPS

Configure no ambiente do serviço `ada-m.service` (arquivo EnvironmentFile privado, com permissão restrita):

```ini
ADA_PUBLIC_URL=https://o00o.com.br
STRIPE_SECRET_KEY=sk_live_COLOQUE_A_CHAVE_SECRETA
STRIPE_WEBHOOK_SECRET=whsec_COLOQUE_O_SEGREDO_DO_WEBHOOK
```

Não coloque essas variáveis no Git, em arquivos estáticos, no APK ou em mensagens. As chaves permanecem somente no backend.

## Painel Stripe

1. Em Configurações → Formas de pagamento, habilite Pix para a conta.
2. Em Desenvolvedores → Webhooks, adicione:
   `https://o00o.com.br/api/stripe/webhook`
3. Selecione:
   - `checkout.session.completed`
   - `checkout.session.async_payment_succeeded`
   - `checkout.session.async_payment_failed`
   - `checkout.session.expired`
4. Copie o segredo do endpoint (`whsec_...`) para `STRIPE_WEBHOOK_SECRET`.
5. Confirme que a conta Stripe está em produção e habilitada para receber Pix em BRL.

## Controle administrativo

O bloqueio individual por suspensão e o bloqueio global do chat continuam disponíveis no painel ADM. Suspender uma conta impede o acesso mesmo que ela tenha uma assinatura paga vigente. Ao reativar a conta, uma assinatura ainda válida volta a permitir acesso.

## Renovação e expiração

- Cada pagamento confirmado gera um período de 30 dias.
- Se o usuário pagar antes do vencimento, o novo período começa após o vencimento vigente, sem perda dos dias restantes.
- Depois do vencimento, o controle de acesso bloqueia o chat automaticamente.
- Pix pela Stripe é pagamento avulso; a renovação exige um novo checkout.
- A página de sucesso do Checkout não libera acesso: somente o webhook assinado confirma o pagamento.

## Publicação

Depois de configurar as variáveis privadas e cadastrar o webhook no Stripe, reinicie `ada-m.service`. Faça um pagamento real de teste controlado e confirme no painel ADM e em `/api/access/me` que a assinatura aparece ativa.
