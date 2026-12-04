# Diário de bordo

Registro cronológico do que foi feito, descoberto e decidido durante a construção. Escrito para estudo posterior:
inclui os becos sem saída e as surpresas, não só o resultado final.

Convenção: cada entrada tem **Contexto → O que fiz → O que aprendi → Próximo passo**.

---

## 2026-12-03 · Incremento 0: fundação

**Contexto.** Repositório base do desafio tem só o "mundo externo" (`nimbus/`, `dados/`, `testes/`). Nada de agente, workflow ou API.
O `origin` apontava para o repositório original; troquei: `origin` agora é o fork `brhenbr/...` e o original ficou como `upstream`.

**O que fiz.**
- `uv add google-adk==2.15.1`: a última 2.x disponível (o enunciado pede ≥ 2.2.0 com versão exata fixada). Ver [ADR-0001](decisoes/ADR-0001-versao-adk.md).
- `pyproject.toml`: declarei o pacote novo `esteira` (`module-name = ["nimbus","esteira"]`), scripts `esteira-api` e `esteira-avaliador`, grupo `dev` (pytest, ruff, bandit).
- `.env` (ignorado) e `.env.example` (versionado, sem segredo).

**Spike do ADK (descartável).** Antes de desenhar qualquer coisa, testei as quatro incertezas do framework com um workflow de brinquedo:

| Pergunta | Resultado |
|----------|-----------|
| Ramos paralelos + junção? | Funciona: `(a, (b, c, d))` dispara em paralelo, `JoinNode` espera todos. |
| `RetryConfig` repete o nó que lança exceção? | Sim, com backoff. Mas repetir uma *escrita* às cegas duplicaria acesso, então a idempotência não pode depender disso ([ADR-0003](decisoes/ADR-0003-idempotencia-verificar-antes.md)). |
| `RequestInput` pausa só o ramo? | Sim. Os ramos irmãos terminam; a chamada `run_async` retorna com a pendência aberta. |
| Retomada depois de "reiniciar"? | Sim: novo `Runner` + novo `SqliteSessionService` sobre o mesmo arquivo retomam de onde parou. |

**Surpresas.**
1. Um workflow só pode ter **um** nó terminal com saída (`multiple terminal nodes produced output`). Todo ramo precisa desembocar na junção final.
2. Reenviar a resposta de uma pendência *já respondida* **reexecuta o nó** em vez de falhar. O ADK não dá o `409`; a minha camada precisa dar ([ADR-0004](decisoes/ADR-0004-409-no-repositorio.md)).
3. Ciclo no grafo funciona (`perguntar → extrair`), útil para o loop "pergunta ao RH até o dado ser válido".
4. `httpx.Client()` custa ~1 s no Windows (carrega certificados). Nos testes, um por sessão.

**Próximo passo.** Núcleo determinístico.

---

## 2026-12-03 · Incremento 1: política em código

- `esteira/politica.py`: `Politica.acessos(time, nivel)` soma `todos` + `por_time` + `por_nivel`, deduplica preservando ordem e marca sensíveis.
  `Politica.universo()` lista tudo o que a política pode conceder (usado no desligamento).
- `gerar_email`: primeiro nome + último sobrenome, minúsculas, sem acentos. "Ana Maria de Souza Pereira" → `ana.pereira@nimbus.dev`. Rejeita nome sem sobrenome e caracteres que não formam e-mail.
- 17 testes. A política **não importa nada de `nimbus/`**: lê `dados/politica.json` direto (é dado de entrada, não o diretório).

## 2026-12-03 · Incremento 2: resiliência dos sistemas

**Ideia central.** Nunca repetir uma escrita às cegas. `503` = nada aconteceu; `504` = aconteceu mas a resposta se perdeu. Como a resposta não distingue os dois, toda tentativa **começa verificando o estado real** (consulta, que nunca falha) e só escreve se o recurso ainda não está lá. Ver [ADR-0003](decisoes/ADR-0003-idempotencia-verificar-antes.md).

- `esteira/sistemas.py`: `_convergir()` é o laço genérico; cada sistema só diz "como verifico" e "como escrevo".
- Chat: além da verificação, `Idempotency-Key = pedido:canal:email`. E-mail: `409` conta como sucesso. Nuvem: só a verificação protege (sem chave).
- Toda chamada HTTP vira uma linha `sistema.chamada` na trilha, com status, tentativa e duração.
- 14 testes contra os sistemas reais (subprocesso) com falhas injetadas. O mais importante: `nuvem grava_e_falha` → **uma** escrita no registro (status 504), a retentativa só verifica, e `duplicado` nunca aparece.

**O que aprendi.** Valores que vão para o caminho da URL (`email`, `time`, `canal`) passam por `_seguro()`: validação por regex + `quote`. Sem isso, um nome como `../admin/reset` viraria injeção de caminho.

---

## 2026-12-03 · Incremento 3: diretório via MCP

- `esteira/diretorio.py`: cliente MCP (streamable HTTP) + `validar()`, que confere tipo, pessoa, time, cargo e nível **em código** e devolve a *primeira* falta como pergunta ao RH ("Qual é o time do Rodrigo Salles?"), uma coisa por vez.
- Um time inexistente ("Jurídico") gera uma pergunta **diferente** da de dado ausente: cita o valor e lista as opções.
- Desligamento: o e-mail vem do **diretório**, não é gerado (a pessoa já existe lá).
- Teste de fronteira: `grep` automatizado garante que nenhum arquivo de `esteira/` lê o arquivo do diretório nem importa `nimbus`.
- **Aprendizado de desempenho:** criar um `httpx.AsyncClient` por consulta custava ~1 s no Windows; agora há um cliente reutilizado. Mesmo assim cada consulta MCP leva ~0,6 s (handshake + chamada + encerramento de sessão).
- `streamablehttp_client` está *deprecated* na `mcp` 1.30 → usei `streamable_http_client(url, http_client=...)`.

## 2026-12-03 · Incremento 4 e 5: observabilidade e o workflow

- **Trilha** (`repositorio.py`): tabela `trilha` com etapas nomeadas (`pedido.recebido`, `agente.extracao`, `diretorio.consulta`, `politica.calculada`, `aprovacao.decisao`, `sistema.chamada`, `conciliacao.admissao`, `modelo.chamada`, ...). Em SQLite, então sobrevive a reinício.
- **Plugin** (`agentes.py::AuditoriaPlugin`): grava `modelo.chamada` com tokens e duração. Como o enunciado avisa, a saída do agente não chega ao plugin como saída de nó; por isso o **pedido estruturado** é gravado pelo nó `validar`, não pelo plugin.
- **Logs JSON** com `pedido_id` e `requisicao_id` por contextvars, e chaves de API mascaradas.
- **Workflow** (`fluxo.py`): ver [ADR-0006](decisoes/ADR-0006-topologia-do-workflow.md). Um achado útil: `LlmAgent(include_contents="none")` é essencial no ciclo de perguntas; sem isso o ADK reenviaria o histórico de sessão a cada rodada.
- **Modelo falso** (`tests/fakes.py`): subclasse de `BaseLlm` com regras determinísticas. Permite testar o **grafo real** (paralelismo, pausas, reinício) sem gastar cota.
- **Resultado:** 11 testes de fluxo cobrindo os passos 2–10 do avaliador, inclusive reinício da API durante a espera e `409` na resposta repetida. A reconciliação final (ler os 4 sistemas e comparar) já pegou nada de errado, mas é ela que fecha a Garantia 3.

### Medição dos modelos (Incremento 6, parte 1)

Ver a tabela e a decisão no [ADR-0005](decisoes/ADR-0005-modelo-gemini.md). Fato que quase passou despercebido: os `gemini-2.5-*` devolvem **404 "no longer available to new users"**. O padrão que eu tinha posto no `.env.example` estava inválido.

### Incidente: `git push` recusado

`push declined due to email privacy restrictions`: o e-mail do commit era o e-mail pessoal, que a conta GitHub marca como privado. Correção: `git config --local user.email <id>+<login>@users.noreply.github.com` (só no repositório, nada global) e `git commit --amend --reset-author` no commit ainda não publicado.

### Incidente: processo de desenvolvimento travando o `uv`

Um `uv run nimbus-diretorio` deixado em segundo plano segurou o `.exe` e fez o `uv run` seguinte falhar (`os error 32`, arquivo em uso). Lição: serviços de apoio de desenvolvimento devem ser encerrados antes de `uv sync`/`uv run` que reinstalem o projeto. Os testes não têm esse problema porque sobem os serviços como `python -c` (sem usar o `.exe`).

---

## 2026-12-03 · Incrementos 6 a 9: validação ao vivo, API, avaliador e endurecimento

**Primeira execução real de ponta a ponta.** Subi a pilha completa (Nimbus + API + Gemini) com o `esteira-avaliador`, que automatiza os 12 passos do enunciado. Resultado na primeira tentativa: **52/52 verificações OK** com `gemini-3.5-flash-lite`, e de novo **52/52** com `gemini-3.1-flash-lite` (o modelo de validação, de cota separada).

| Rodada | Modelo | Verificações | Chamadas ao modelo | Tokens (entrada/saída) | Latência média |
|--------|--------|--------------|--------------------|------------------------|----------------|
| 1 | `gemini-3.5-flash-lite` | 52/52 | 9 | 5.083 / 754 | 1,2 s |
| 2 | `gemini-3.1-flash-lite` | 52/52 | 9 | 5.083 / 791 | 2,0 s |

Custo por rodada: centavos. As 9 chamadas vêm de 7 pedidos + 2 rodadas extras de pergunta ao RH (Jurídico → Dados).

**Testes (85 + 12 ao vivo).**
- `test_politica` (17): soma dos blocos, sensíveis, universo, e-mail.
- `test_sistemas_resiliencia` (14): falhas injetadas contra os sistemas reais.
- `test_diretorio` (18): MCP, validação, perguntas, fronteira do código.
- `test_fluxo` (11): o grafo ADK real com modelo falso, incluindo reinício e `409`.
- `test_api` (15): contrato (campos, 404/409/422, trilha, injeção de prompt).
- `test_extracao_llm` (12, opt-in `ESTEIRA_TESTE_LLM=1`): variações de redação, texto hostil, conversa multi-turno. 12/12 nos dois modelos.

**Decisões de endurecimento.**
- Retry de rede do Gemini (`HttpRetryOptions`, 4 tentativas) para 429/503/timeout não derrubarem o pedido.
- `bandit` zerado: troquei `assert` por exceções explícitas e f-strings SQL por SQL constante (o risco era nulo, mas o achado sumiu e o código ficou mais claro). O `avaliador.py` fica fora do bandit por ser ferramenta de teste.
- Workflow de CI (`.github/workflows/ci.yml`): ruff + bandit + pytest (sem chamar o modelo). **Incluído, mas nunca executado no fork** (Actions desligado e fora do escopo do enunciado); as mesmas verificações foram rodadas localmente.

**Para estudar depois, o que mais ensina:**
1. `docs/arquitetura.md` seção 4 (a nuvem que "grava e falha") e o teste `test_nuvem_grava_e_falha_nao_duplica`: é a Garantia 3 em 20 linhas.
2. O spike (Incremento 0): a surpresa de que reenviar a resposta *reexecuta* o nó. Sem o teste de `409`, isso passaria despercebido.
3. O benchmark de modelos: modelos "flash" cheios gastaram ~6× mais tokens de saída que os "lite" sem acertar mais.

**Limitações conhecidas (honestas).**
- Sem identidade por pessoa: quem alcançar a API e souber o `pendencia_id` responde a aprovação (fora do escopo do enunciado). Há uma chave de API **opcional** (Incremento 8, ADR-0008) que protege o acesso, mas não distingue RH de gestor.
- Reinício **durante** a criação de acessos não é tratado (também fora do escopo): o pedido ficaria `processando`. A idempotência permitiria reprocessar, mas não há varredura de retomada.
- Dois pedidos simultâneos para a mesma pessoa não são serializados entre si (o enunciado garante um pedido por vez).
- `ESTEIRA_TENTATIVAS_MAX=8` com backoff até 3 s: um sistema fora do ar por mais de ~20 s esgota as tentativas internas; o ADK ainda repete o nó 3× (≈ 1 minuto no total), e depois o pedido vira `falhou` com o motivo na trilha.

## Incremento 8 · Revisão pós-entrega (2026-12-03)

Depois da entrega funcional, o dono do projeto fez perguntas que expuseram lacunas. O que mudou:

- **Bug achado:** o modelo padrão em `config.py` ainda era `gemini-2.5-flash` (404 para contas novas). Eu tinha corrigido só o `.env.example` e dito que estava corrigido. Agora o padrão é `gemini-3.5-flash-lite`. Só afetaria quem rodasse sem `ESTEIRA_MODELO` definido.
- **Histórico do Git reescrito:** o `Descricao Projeto.pdf` (material local, publicado por engano num `git add -A`) foi removido de todos os commits e do `origin/main` (`--force-with-lease`). Pastas `dados/`, `nimbus/` e `testes/` conferidas contra o repositório base: idênticas.
- **Lacuna de documentação:** não havia registro de testes, casos de uso nem evidências, nem documento da política de aprovação. Criados [testes/plano-e-evidencias.md](testes/plano-e-evidencias.md) (89 testes passando e 52/52 do avaliador, com saídas em `testes/evidencias/`) e [politica-de-aprovacao.md](politica-de-aprovacao.md).
- **Revisão de código:** [revisao-de-codigo.md](revisao-de-codigo.md), com 8 achados de gravidade baixa a média, nenhum afetando o aceite.
- **Autenticação opcional:** [ADR-0008](decisoes/ADR-0008-autenticacao-opcional-por-chave.md). Desligada por padrão porque o avaliador chama a API sem cabeçalho; torná-la obrigatória reprovaria a entrega.
- **Lição:** "funciona" e "está documentado e provado" são entregas diferentes. A primeira versão do diário contava 85 testes; eram 75 do projeto + 10 do repositório base (hoje 79 + 10 = 89).

## Encerramento do projeto

- **UAT aprovado** pelo dono do projeto, com base em [testes/plano-e-evidencias.md](testes/plano-e-evidencias.md): suíte com 89 testes passando, avaliador 52/52 e extração com modelo real 12/12 em dois modelos.
- **CI:** o workflow fica no repositório como incluído e não executado; o dono não pretende ativar o Actions, que está fora do escopo do enunciado.
- **Pendências aceitas, fora de escopo:** identidade por pessoa na aprovação, reinício durante o provisionamento e os achados R1 a R8 da [revisão de código](revisao-de-codigo.md).
