"""Persistência da esteira em SQLite: pedidos, pendências e trilha de auditoria.

É a fonte da verdade do que o RH e o gestor enxergam pela API, e sobrevive a
reinício. O ADK guarda o estado de execução do workflow (sessão); este módulo
guarda o estado de *negócio*. A separação importa por dois motivos:

- a trilha é consultável sem depender do formato interno de sessão do ADK;
- a regra "responder a mesma pendência duas vezes dá 409" precisa de uma
  transição atômica (`UPDATE ... WHERE aberta = 1`), que o ADK não oferece.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from esteira.observabilidade import obter_logger

log = obter_logger("repositorio")

ESQUEMA = """
CREATE TABLE IF NOT EXISTS pedidos (
    pedido_id     TEXT PRIMARY KEY,
    texto         TEXT NOT NULL,
    situacao      TEXT NOT NULL,
    pedido_json   TEXT,
    criados_json  TEXT NOT NULL DEFAULT '[]',
    revogados_json TEXT NOT NULL DEFAULT '[]',
    criado_em     TEXT NOT NULL,
    atualizado_em TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pendencias (
    id            TEXT NOT NULL,
    pedido_id     TEXT NOT NULL,
    tipo          TEXT NOT NULL,
    dados_json    TEXT NOT NULL,
    aberta        INTEGER NOT NULL DEFAULT 1,
    resposta_json TEXT,
    criada_em     TEXT NOT NULL,
    respondida_em TEXT,
    PRIMARY KEY (pedido_id, id)
);
CREATE TABLE IF NOT EXISTS trilha (
    seq       INTEGER PRIMARY KEY AUTOINCREMENT,
    pedido_id TEXT NOT NULL,
    horario   TEXT NOT NULL,
    etapa     TEXT NOT NULL,
    detalhe_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_trilha_pedido ON trilha (pedido_id, seq);
"""


def agora() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


class Repositorio:
    def __init__(self, caminho: Path | str) -> None:
        if str(caminho) != ":memory:":
            Path(caminho).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(caminho), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.executescript(ESQUEMA)

    def fechar(self) -> None:
        with self._lock:
            self._conn.close()

    # Pedidos

    def criar_pedido(self, pedido_id: str, texto: str) -> None:
        agora_ = agora()
        with self._lock:
            self._conn.execute(
                "INSERT INTO pedidos (pedido_id, texto, situacao, criado_em, atualizado_em)"
                " VALUES (?, ?, 'processando', ?, ?)",
                (pedido_id, texto, agora_, agora_),
            )

    def atualizar_situacao(self, pedido_id: str, situacao: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE pedidos SET situacao = ?, atualizado_em = ? WHERE pedido_id = ?",
                (situacao, agora(), pedido_id),
            )

    def salvar_pedido_estruturado(self, pedido_id: str, pedido: dict[str, Any]) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE pedidos SET pedido_json = ?, atualizado_em = ? WHERE pedido_id = ?",
                (json.dumps(pedido, ensure_ascii=False), agora(), pedido_id),
            )

    _SQL_LER = {
        "criados": "SELECT criados_json FROM pedidos WHERE pedido_id = ?",
        "revogados": "SELECT revogados_json FROM pedidos WHERE pedido_id = ?",
    }
    _SQL_GRAVAR = {
        "criados": "UPDATE pedidos SET criados_json = ?, atualizado_em = ? WHERE pedido_id = ?",
        "revogados": "UPDATE pedidos SET revogados_json = ?, atualizado_em = ? WHERE pedido_id = ?",
    }

    def adicionar_acessos(self, pedido_id: str, campo: str, itens: list[dict[str, Any]]) -> None:
        """Acrescenta itens a `criados` ou `revogados` sem repetir (idempotente por conteúdo)."""
        if campo not in self._SQL_LER:
            raise ValueError(campo)
        with self._lock:
            atual = json.loads(self._conn.execute(self._SQL_LER[campo], (pedido_id,)).fetchone()[0])
            for item in itens:
                if item not in atual:
                    atual.append(item)
            self._conn.execute(self._SQL_GRAVAR[campo], (json.dumps(atual, ensure_ascii=False), agora(), pedido_id))

    def obter_pedido(self, pedido_id: str) -> dict[str, Any] | None:
        with self._lock:
            linha = self._conn.execute("SELECT * FROM pedidos WHERE pedido_id = ?", (pedido_id,)).fetchone()
        if linha is None:
            return None
        return {
            "pedido_id": linha["pedido_id"],
            "texto": linha["texto"],
            "situacao": linha["situacao"],
            "pedido": json.loads(linha["pedido_json"]) if linha["pedido_json"] else None,
            "criados": json.loads(linha["criados_json"]),
            "revogados": json.loads(linha["revogados_json"]),
            "criado_em": linha["criado_em"],
            "atualizado_em": linha["atualizado_em"],
        }

    # Pendências

    def abrir_pendencia(self, pedido_id: str, pendencia_id: str, tipo: str, dados: dict[str, Any]) -> None:
        """Registra uma pendência aberta. Reabrir um id já existente é um no-op (o nó pode reexecutar)."""
        with self._lock:
            self._conn.execute(
                "INSERT OR IGNORE INTO pendencias (id, pedido_id, tipo, dados_json, criada_em)"
                " VALUES (?, ?, ?, ?, ?)",
                (pendencia_id, pedido_id, tipo, json.dumps(dados, ensure_ascii=False), agora()),
            )

    def pendencia_aberta(self, pedido_id: str) -> dict[str, Any] | None:
        with self._lock:
            linha = self._conn.execute(
                "SELECT * FROM pendencias WHERE pedido_id = ? AND aberta = 1 ORDER BY criada_em DESC, rowid DESC LIMIT 1",
                (pedido_id,),
            ).fetchone()
        return self._pendencia(linha)

    def obter_pendencia(self, pedido_id: str, pendencia_id: str) -> dict[str, Any] | None:
        with self._lock:
            linha = self._conn.execute(
                "SELECT * FROM pendencias WHERE pedido_id = ? AND id = ?", (pedido_id, pendencia_id)
            ).fetchone()
        return self._pendencia(linha)

    def fechar_pendencia(self, pedido_id: str, pendencia_id: str, resposta: dict[str, Any]) -> bool:
        """Transição atômica aberta -> respondida. Devolve False se já estava fechada ou não existe."""
        with self._lock:
            cursor = self._conn.execute(
                "UPDATE pendencias SET aberta = 0, resposta_json = ?, respondida_em = ?"
                " WHERE pedido_id = ? AND id = ? AND aberta = 1",
                (json.dumps(resposta, ensure_ascii=False), agora(), pedido_id, pendencia_id),
            )
            return cursor.rowcount == 1

    @staticmethod
    def _pendencia(linha: sqlite3.Row | None) -> dict[str, Any] | None:
        if linha is None:
            return None
        return {
            "id": linha["id"],
            "pedido_id": linha["pedido_id"],
            "tipo": linha["tipo"],
            "dados": json.loads(linha["dados_json"]),
            "aberta": bool(linha["aberta"]),
            "resposta": json.loads(linha["resposta_json"]) if linha["resposta_json"] else None,
        }

    def contar_pendencias(self, pedido_id: str, tipo: str | None = None) -> int:
        consulta = "SELECT COUNT(*) FROM pendencias WHERE pedido_id = ?"
        parametros: list[Any] = [pedido_id]
        if tipo:
            consulta += " AND tipo = ?"
            parametros.append(tipo)
        with self._lock:
            return int(self._conn.execute(consulta, parametros).fetchone()[0])

    # Trilha de auditoria

    def registrar(self, pedido_id: str, etapa: str, detalhe: dict[str, Any] | None = None) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO trilha (pedido_id, horario, etapa, detalhe_json) VALUES (?, ?, ?, ?)",
                (pedido_id, agora(), etapa, json.dumps(detalhe or {}, ensure_ascii=False, default=str)),
            )

    def trilha(self, pedido_id: str) -> list[dict[str, Any]]:
        with self._lock:
            linhas = self._conn.execute(
                "SELECT horario, etapa, detalhe_json FROM trilha WHERE pedido_id = ? ORDER BY seq",
                (pedido_id,),
            ).fetchall()
        return [
            {"horario": linha["horario"], "etapa": linha["etapa"], "detalhe": json.loads(linha["detalhe_json"])}
            for linha in linhas
        ]

    # Métricas operacionais

    def metricas(self) -> dict[str, Any]:
        with self._lock:
            por_situacao = dict(
                self._conn.execute("SELECT situacao, COUNT(*) FROM pedidos GROUP BY situacao").fetchall()
            )
            chamadas = self._conn.execute(
                "SELECT json_extract(detalhe_json, '$.sistema') AS sistema,"
                " json_extract(detalhe_json, '$.resultado') AS resultado, COUNT(*) AS n"
                " FROM trilha WHERE etapa = 'sistema.chamada' GROUP BY sistema, resultado"
            ).fetchall()
            tokens = self._conn.execute(
                "SELECT COALESCE(SUM(json_extract(detalhe_json, '$.tokens_entrada')), 0),"
                " COALESCE(SUM(json_extract(detalhe_json, '$.tokens_saida')), 0), COUNT(*)"
                " FROM trilha WHERE etapa = 'modelo.chamada'"
            ).fetchone()
        return {
            "pedidos_por_situacao": {k: v for k, v in por_situacao.items()},
            "chamadas_aos_sistemas": [
                {"sistema": c["sistema"], "resultado": c["resultado"], "total": c["n"]} for c in chamadas
            ],
            "modelo": {"chamadas": tokens[2], "tokens_entrada": tokens[0], "tokens_saida": tokens[1]},
        }
