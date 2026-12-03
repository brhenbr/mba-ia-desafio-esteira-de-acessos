"""Logging estruturado (JSON, uma linha por evento) com correlação por pedido.

Todo log carrega `pedido_id` e `etapa` quando disponíveis, via contextvars, o
que permite acompanhar um pedido de ponta a ponta com um `grep`/`jq`.
Segredos nunca são logados: `mascarar` remove chaves de API de qualquer texto.
"""

from __future__ import annotations

import contextvars
import json
import logging
import logging.handlers
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

pedido_id_ctx: contextvars.ContextVar[str | None] = contextvars.ContextVar("pedido_id", default=None)
requisicao_id_ctx: contextvars.ContextVar[str | None] = contextvars.ContextVar("requisicao_id", default=None)

_PADRAO_CHAVE = re.compile(r"(AIza[0-9A-Za-z_\-]{20,})")
_CAMPOS_PADRAO = set(logging.LogRecord("", 0, "", 0, "", (), None).__dict__) | {"message", "asctime"}


def mascarar(texto: str) -> str:
    """Remove chaves de API do Google de um texto antes de ele ir para log."""
    return _PADRAO_CHAVE.sub("***", texto)


class FormatoJson(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        evento: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "nivel": record.levelname,
            "logger": record.name,
            "msg": mascarar(record.getMessage()),
        }
        if (pedido := pedido_id_ctx.get()) is not None:
            evento["pedido_id"] = pedido
        if (requisicao := requisicao_id_ctx.get()) is not None:
            evento["requisicao_id"] = requisicao
        for chave, valor in record.__dict__.items():
            if chave not in _CAMPOS_PADRAO and not chave.startswith("_"):
                evento[chave] = valor
        if record.exc_info:
            evento["erro"] = mascarar(self.formatException(record.exc_info))
        return json.dumps(evento, ensure_ascii=False, default=str)


def configurar_logs(nivel: str = "INFO", arquivo: Path | None = None) -> None:
    """Configura o logger `esteira` (idempotente): console + arquivo rotativo opcional."""
    raiz = logging.getLogger("esteira")
    raiz.setLevel(nivel)
    raiz.propagate = False
    for h in list(raiz.handlers):
        raiz.removeHandler(h)
        h.close()
    formato = FormatoJson()
    console = logging.StreamHandler()
    console.setFormatter(formato)
    raiz.addHandler(console)
    if arquivo is not None:
        arquivo.parent.mkdir(parents=True, exist_ok=True)
        rotativo = logging.handlers.RotatingFileHandler(
            arquivo, maxBytes=5_000_000, backupCount=3, encoding="utf-8"
        )
        rotativo.setFormatter(formato)
        raiz.addHandler(rotativo)
    # Bibliotecas barulhentas no nível WARNING; a trilha de negócio fica em `esteira.*`.
    for nome in ("httpx", "httpcore", "mcp", "google_adk", "google_genai", "uvicorn.access"):
        logging.getLogger(nome).setLevel(logging.WARNING)


def obter_logger(nome: str) -> logging.Logger:
    return logging.getLogger(f"esteira.{nome}")
