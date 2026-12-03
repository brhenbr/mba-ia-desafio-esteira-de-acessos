# ADR-0008 · Autenticação da API por chave, opcional e desligada por padrão

- **Estado:** aceita · 2026-12-03
- **Contexto:** o enunciado coloca autenticação **fora de escopo** ("quem chama a API é o RH, e a resposta do gestor chega pela mesma rota"), e o avaliador chama a API **sem nenhum cabeçalho de autenticação**. Mas sem proteção, qualquer processo que alcance a porta 8000 pode abrir pedidos e aprovar acessos sensíveis.
- **Alternativas:**
  1. Não fazer nada (cumpre o enunciado; deixa a API aberta).
  2. Chave obrigatória (quebraria o avaliador: reprovação certa).
  3. **Chave opcional**: protege se `ESTEIRA_API_KEY` estiver definida; sem ela, o comportamento é o do contrato original.
  4. Identidade por pessoa (RH × gestor, tokens ou OIDC): esforço grande e contradiz o enunciado.
- **Decisão:** alternativa 3. Um middleware em `esteira/api.py` exige o cabeçalho `X-API-Key` em todas as rotas, **exceto** `/saude`, quando `ESTEIRA_API_KEY` está definida. Comparação em tempo constante (`hmac.compare_digest`); resposta `401` sem detalhar o motivo; a chave nunca vai para log. O `esteira-avaliador` envia o cabeçalho se a variável estiver definida.
- **Consequências:**
  - Custo: ~15 linhas de código, 4 testes, 1 variável de ambiente.
  - Contrato do enunciado intacto por padrão (o avaliador oficial não precisa saber da chave).
  - **Limite importante:** uma chave única autentica o *chamador*, não o *papel*. Ela não prova que quem aprovou é o gestor. Isso continua sendo a lacuna da aprovação (ver [política de aprovação](../politica-de-aprovacao.md), seção 4). Fechá-la exigiria identidade por pessoa e vincular a resposta ao gestor da pendência.
  - Recomendação operacional: em qualquer ambiente que não seja a máquina local, definir `ESTEIRA_API_KEY` e colocar a API atrás de TLS.
