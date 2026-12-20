# ADA-M Android nativo

Projeto Android inicial em Kotlin + Jetpack Compose, com identidade escura e acento vermelho ADA-M.

## Estado desta etapa

- Estrutura Android independente em `android/`.
- Cadastro/login ligados às rotas existentes `/api/access/register` e `/api/access/login`.
- Sessão HTTP por cookie mantida em memória durante a execução do app.
- Chat ligado a `POST /api/chat` com histórico limitado às 20 mensagens mais recentes.
- O site e o serviço VPS não são alterados por este projeto.

## Abrir e compilar

Abra a pasta `android/` no Android Studio com JDK 17 e Android SDK 36. O Android Studio poderá gerar o Gradle Wrapper na primeira abertura. Execute primeiro em emulador ou aparelho físico.

## Próximas etapas obrigatórias antes de distribuição

1. Validar o contrato real do endpoint de chat e o comportamento de sessão no servidor.
2. Persistir a sessão de forma segura entre reinicializações, com armazenamento protegido pelo Android Keystore.
3. Implementar histórico remoto, anexos, voz, notificações e telas de assinatura/estado de acesso.
4. Adicionar ícones, splash screen e assets oficiais da marca extraídos do site.
5. Adicionar testes automatizados, política de privacidade, formulário Data safety e fluxo de exclusão de conta.
6. Configurar assinatura de release e gerar Android App Bundle (.aab).
7. Revisar o fluxo de cobrança digital e as regras vigentes do Google Play antes de habilitar compra no app.

## Segurança

Não incluir chaves privadas do modelo, Stripe, Pix, executor ou administração no APK. Toda chamada de IA e pagamento deve continuar no backend. O APK não deve receber permissões administrativas do servidor.
