# Plano incremental

Entrega em incrementos pequenos, cada um fechando com testes verdes, documentação atualizada e um commit.
O backlog está ordenado por **risco técnico primeiro** (o que mais pode invalidar a arquitetura vem antes).

| # | Incremento | Resultado verificável | Estado |
|---|-----------|-----------------------|--------|
| 0 | Fundação | `uv sync` ok, ADK fixado, `.env.example`, docs, CI, spike do ADK | feito |
| 1 | Núcleo determinístico | Política em código + geração de e-mail, com testes | feito |
| 2 | Resiliência dos sistemas | Clientes idempotentes; nenhuma chamada `duplicado` sob falhas | feito |
| 3 | Diretório via MCP | Cliente MCP + validação de time/cargo/nível/pessoa | feito |
| 4 | Trilha e observabilidade | Trilha em SQLite, logs JSON, plugin do modelo, métricas | feito |
| 5 | Workflow ADK | Grafo com paralelismo, aprovação e desligamento (modelo falso) | feito |
| 6 | Agente Gemini real | Extração estruturada; escolha de modelo por medição | feito |
| 7 | API | Contrato completo, `409`, retomada pós-reinício | feito |
| 8 | Fluxo do avaliador | Script que roda os 12 passos e confere cada critério | feito (52/52 com 2 modelos) |
| 9 | Endurecimento | Segurança, revisão final, README final | feito (revisão contínua; ver diário) |

## Definição de pronto (vale para todo incremento)

- testes novos e antigos passando (`uv run pytest`);
- `ruff` e `bandit` sem achados novos;
- decisão relevante registrada em `docs/decisoes/`;
- entrada no `docs/diario-de-bordo.md`;
- commit pequeno, convencional, na `main`.

## Critérios de aceite do desafio

Rastreados no [README](../README.md#garantias) (cada garantia aponta o arquivo e o teste que a sustenta).
