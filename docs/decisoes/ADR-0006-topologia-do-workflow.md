# ADR-0006 · Topologia do workflow

- **Estado:** aceita · 2026-12-03
- **Contexto:** o grafo precisa de: loop de perguntas ao RH, roteamento admissão/desligamento, 4 ramos paralelos, aprovação que **não** bloqueia os ramos irmãos, junção, e um único nó terminal com saída (restrição descoberta no spike).
- **Decisão** (diagrama completo em [arquitetura.md](../arquitetura.md)):
  1. `iniciar → extrator → validar` com rota `perguntar` fazendo ciclo `perguntar → extrator`.
  2. Admissão: `planejar_admissao` faz fan-out para `prov_email|github|chat|nuvem` **e** `aprovacao`; `aprovacao → prov_sensiveis`; os cinco entram no `JoinNode` e seguem para `concluir_admissao`.
  3. Desligamento: fan-out para `rev_*`, `JoinNode`, `concluir_desligamento`.
  4. Os `concluir_*` **reconciliam**: leem o estado real dos 4 sistemas e comparam com o esperado. Só então marcam `concluido`.
- **Por que `aprovacao` sempre existe no grafo (mesmo sem sensíveis):** o `JoinNode` espera todos os predecessores; um ramo opcional travaria a junção. Sem sensíveis, o nó devolve imediatamente `{"necessario": false}`.
- **Por que reconciliar:** a Garantia 3 diz "sem acesso faltando e sem duplicado". A reconciliação transforma isso em verificação executável a cada pedido, não em esperança.
- **Alternativas descartadas:** um nó único que provisiona os 4 sistemas com `asyncio.gather` (esconde o paralelismo do grafo, e o enunciado pede o grafo); roteamento condicional para pular a aprovação (quebra a junção).
