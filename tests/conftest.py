"""Fixtures compartilhadas: serviços reais da Nimbus em portas alternativas.

Os testes de integração sobem `nimbus/` como *subprocesso* (é o "mundo externo",
nunca importado pela solução) em portas diferentes das de desenvolvimento, com a
espera de escrita reduzida para a suíte ficar rápida.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import httpx
import pytest

from esteira.config import RAIZ, Config, carregar_config
from esteira.repositorio import Repositorio

PORTA_SISTEMAS = 18100
PORTA_MCP = 18765


def _porta_aberta(porta: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.2)
        return s.connect_ex(("127.0.0.1", porta)) == 0


def _aguardar(porta: int, limite_s: float = 20.0) -> None:
    fim = time.time() + limite_s
    while time.time() < fim:
        if _porta_aberta(porta):
            return
        time.sleep(0.1)
    raise RuntimeError(f"serviço não subiu na porta {porta}")


@pytest.fixture(scope="session")
def nimbus_no_ar() -> Iterator[dict[str, str]]:
    """Sobe sistemas simulados + diretório MCP (subprocessos) e devolve as URLs."""
    env = {**os.environ, "NIMBUS_ESPERA_MS": "40", "PYTHONIOENCODING": "utf-8"}
    codigo_sistemas = (
        "import uvicorn; from nimbus.sistemas import app; "
        f"uvicorn.run(app, host='127.0.0.1', port={PORTA_SISTEMAS}, log_level='warning')"
    )
    codigo_mcp = (
        "from nimbus import diretorio_mcp as m; "
        f"m.mcp.settings.port = {PORTA_MCP}; m.mcp.run(transport='streamable-http')"
    )
    procs = []
    for codigo, porta in ((codigo_sistemas, PORTA_SISTEMAS), (codigo_mcp, PORTA_MCP)):
        if _porta_aberta(porta):
            raise RuntimeError(f"porta de teste {porta} já está em uso")
        procs.append(
            subprocess.Popen(  # noqa: S603
                [sys.executable, "-c", codigo], cwd=RAIZ, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )
        )
        _aguardar(porta)
    yield {
        "sistemas": f"http://127.0.0.1:{PORTA_SISTEMAS}",
        "mcp": f"http://127.0.0.1:{PORTA_MCP}/mcp",
    }
    for p in procs:
        p.terminate()
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            p.kill()


@pytest.fixture
def config(nimbus_no_ar: dict[str, str], tmp_path: Path) -> Config:
    base = carregar_config()
    return replace(
        base,
        sistemas_url=nimbus_no_ar["sistemas"],
        diretorio_mcp_url=nimbus_no_ar["mcp"],
        db_caminho=tmp_path / "esteira.db",
        log_arquivo=None,
        api_chave=None,
        tentativas_max=8,
        espera_inicial_s=0.01,
        espera_max_s=0.05,
    )


@pytest.fixture(scope="session")
def _cliente_admin(nimbus_no_ar: dict[str, str]) -> Iterator[httpx.Client]:
    # Criar httpx.Client é caro no Windows (carrega certificados); um por sessão basta.
    with httpx.Client(base_url=nimbus_no_ar["sistemas"], timeout=10) as c:
        yield c


@pytest.fixture
def admin(_cliente_admin: httpx.Client) -> Iterator[httpx.Client]:
    """Cliente das rotas /admin; reseta os sistemas e as falhas antes e depois de cada teste."""
    _cliente_admin.post("/admin/reset")
    yield _cliente_admin
    _cliente_admin.post("/admin/reset")


@pytest.fixture
def repo(config: Config) -> Iterator[Repositorio]:
    r = Repositorio(config.db_caminho)
    yield r
    r.fechar()
