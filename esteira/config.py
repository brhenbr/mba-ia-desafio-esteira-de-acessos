"""Configuração da esteira, lida de variáveis de ambiente (e do `.env`, que fica fora do Git)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

RAIZ = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Config:
    sistemas_url: str
    diretorio_mcp_url: str
    politica_caminho: Path
    db_caminho: Path
    host: str
    porta: int
    modelo: str
    log_nivel: str
    log_arquivo: Path | None
    tentativas_max: int
    espera_inicial_s: float
    espera_max_s: float
    timeout_http_s: float
    api_chave: str | None = None  # autenticação opt-in da API (ESTEIRA_API_KEY); None = desligada

    @property
    def chave_api_presente(self) -> bool:
        return bool(os.environ.get("GOOGLE_API_KEY") or os.environ.get("GEMINI_API_KEY"))


def _caminho(valor: str) -> Path:
    caminho = Path(valor)
    return caminho if caminho.is_absolute() else RAIZ / caminho


def carregar_config() -> Config:
    """Carrega a configuração. Valores do ambiente têm precedência sobre o `.env`."""
    load_dotenv(RAIZ / ".env", override=False)
    env = os.environ.get
    log_arquivo = env("ESTEIRA_LOG_ARQUIVO", "var/esteira.log")
    return Config(
        sistemas_url=env("NIMBUS_SISTEMAS_URL", "http://localhost:8100").rstrip("/"),
        diretorio_mcp_url=env("NIMBUS_DIRETORIO_MCP_URL", "http://localhost:8765/mcp"),
        politica_caminho=_caminho(env("ESTEIRA_POLITICA", "dados/politica.json")),
        db_caminho=_caminho(env("ESTEIRA_DB", "var/esteira.db")),
        host=env("ESTEIRA_HOST", "127.0.0.1"),
        porta=int(env("ESTEIRA_PORTA", "8000")),
        modelo=env("ESTEIRA_MODELO", "gemini-3.5-flash-lite"),
        log_nivel=env("ESTEIRA_LOG_NIVEL", "INFO").upper(),
        log_arquivo=_caminho(log_arquivo) if log_arquivo else None,
        tentativas_max=int(env("ESTEIRA_TENTATIVAS_MAX", "8")),
        espera_inicial_s=float(env("ESTEIRA_ESPERA_INICIAL_S", "0.3")),
        espera_max_s=float(env("ESTEIRA_ESPERA_MAX_S", "3.0")),
        timeout_http_s=float(env("ESTEIRA_TIMEOUT_HTTP_S", "10")),
        api_chave=env("ESTEIRA_API_KEY") or None,
    )
