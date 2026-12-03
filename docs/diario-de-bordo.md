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
