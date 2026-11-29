# Engenharia reversa de APIs na ADA-M

A ADA-M pode iniciar a captura com `network_start`, navegar e interagir com o site pelo Chromium e finalizar com `network_stop`.

Ao finalizar, o backend:
- agrupa chamadas observadas por método, host e padrão de caminho;
- normaliza segmentos numéricos, UUIDs e identificadores longos para `{id}`;
- lista nomes de parâmetros de query, status HTTP, tipos de conteúdo e frequência;
- produz um esqueleto OpenAPI 3.1 e um cliente Python baseado apenas nos metadados disponíveis.

## Limites e segurança

- A análise usa somente o HAR redigido já produzido pelo Browser Service.
- Cabeçalhos, cookies, tokens e corpos de request/response não são armazenados nem inferidos.
- O OpenAPI não inventa schemas de payload; operações indicam explicitamente quando o schema do corpo não foi observado.
- O cliente Python gerado é código de referência inerte, usa a biblioteca padrão e não inclui credenciais.
- A ADA-M nunca executa automaticamente o cliente gerado. Revise endpoints, parâmetros, autenticação e schemas antes de utilizá-lo.
