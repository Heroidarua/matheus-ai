# Pix manual — ADA-M

A assinatura mensal custa R$ 20,00. O usuário autenticado copia a chave Pix configurada, realiza a transferência no aplicativo do banco e envia uma foto ou captura de tela do comprovante.

## Configuração

Opcionalmente, configure a chave no ambiente protegido do serviço:

```env
ADA_PIX_KEY=562cc2de-7775-4303-9ec5-866f19d9b2c0
ADA_PRIVATE_DIR=/opt/ada-m/private
```

Se ADA_PIX_KEY não estiver definida, a aplicação usa a chave Pix aleatória padrão cadastrada para a ADA-M. Não são necessárias credenciais do Mercado Pago, Access Token, Client Secret ou webhook.

## Aprovação

1. O usuário solicita o pagamento Pix de R$ 20,00.
2. A ADA-M cria uma solicitação pendente associada à conta.
3. O usuário envia uma imagem JPG, PNG ou WEBP do comprovante (máximo 5 MB). PDFs e outros documentos são recusados pela interface e pela API; a API valida a assinatura real do arquivo para impedir que um PDF seja enviado com MIME de imagem.
4. O comprovante fica em diretório privado e só pode ser consultado por administrador autenticado.
5. O administrador confere o crédito diretamente no banco e clica em “Confirmar Pix e liberar 30 dias”.
6. A assinatura é ativada por 30 dias. O comprovante sozinho nunca libera acesso.

A chave Pix é uma chave de transferência. O app do banco do pagador pode pedir confirmação dos dados do recebedor antes de concluir.
