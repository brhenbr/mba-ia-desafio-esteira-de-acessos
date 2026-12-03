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
