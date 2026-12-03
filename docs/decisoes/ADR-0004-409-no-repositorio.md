# ADR-0004 · O `409` de pendência respondida mora no repositório, não no ADK

- **Estado:** aceita · 2026-12-03
- **Contexto:** no spike, reenviar a resposta de uma pendência já respondida **reexecutou o nó** (o ADK não rejeitou). O contrato exige `409` e que nada mude.
- **Decisão:** as pendências são registradas em SQLite (`pendencias`). Responder = `UPDATE ... SET aberta=0 WHERE aberta=1`; se `rowcount != 1`, é `409`. Só depois da transição bem-sucedida o ADK é retomado.
- **Consequências:** a transição é atômica (duas respostas simultâneas: só uma passa). O estado de negócio (pedido, pendência, trilha) fica separado da sessão do ADK, que guarda só o estado de execução.
