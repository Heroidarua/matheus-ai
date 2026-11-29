# Engenharia reversa de APIs na ADA-M

A ADA-M inicia a captura completa com `network_start`, navega e interage com o site pelo Chromium e finaliza com `network_stop`.

## Dados capturados
- URL completa e parâmetros de query, sem ocultação de valores.
- Cabeçalhos HTTP de requisição e resposta, incluindo Authorization e Cookie quando fornecidos pelo navegador.
- Cookies enviados e cookies recebidos via Set-Cookie.
- Corpos de requisição e resposta em texto, JSON, formulários ou base64 para conteúdo binário.
- Status HTTP, tipo de conteúdo, redirecionamentos e método.

A captura é mantida temporariamente na memória da sessão e devolvida no HAR 1.2. O limite operacional é de 40 eventos e 8 MiB de payload por sessão; cada corpo é limitado a 512 KiB e pode ser marcado como truncado. Encerrar/fechar a sessão descarta os dados em memória.

## Análise e geração
- Agrupa chamadas por método, host e padrão de caminho.
- Normaliza segmentos de IDs para `{id}`.
- Produz um esqueleto OpenAPI 3.1 com parâmetros observados.
- Gera um cliente Python de referência.

O OpenAPI não inventa schemas que não estejam presentes na captura. O cliente gerado não é executado automaticamente.

**Atenção operacional:** o HAR completo pode conter tokens, cookies, credenciais e dados pessoais presentes no tráfego. Como o resultado é enviado ao agente ADA-M para análise, ele também seguirá o caminho de processamento do modelo configurado na instalação.
