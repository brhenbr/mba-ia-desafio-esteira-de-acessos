"""API HTTP da esteira (FastAPI), seguindo exatamente o contrato do desafio.

    POST /pedidos                          abre um pedido (texto livre)
    POST /pedidos/{id}/respostas           responde uma pendência (RH ou gestor)
    GET  /pedidos/{id}                     estado do pedido
    GET  /pedidos/{id}/trilha              trilha de auditoria

Extras operacionais (fora do contrato): GET /saude e GET /metricas.
Sobe com `uv run esteira-api` em http://localhost:8000.
"""

from __future__ import annotations

import hmac
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import uvicorn
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from esteira.config import Config, carregar_config
from esteira.observabilidade import configurar_logs, obter_logger, pedido_id_ctx, requisicao_id_ctx
from esteira.servico import (
    Esteira,
    PedidoNaoEncontrado,
    PendenciaInvalida,
    RespostaInvalida,
    criar_esteira,
)

log = obter_logger("api")

TAMANHO_MAX_TEXTO = 2000


class NovoPedido(BaseModel):
    texto: str = Field(min_length=1, max_length=TAMANHO_MAX_TEXTO)


class NovaResposta(BaseModel):
    pendencia_id: str = Field(min_length=1, max_length=100)
    resposta: dict[str, Any]


def criar_app(config: Config | None = None, *, esteira: Esteira | None = None) -> FastAPI:
    """Fábrica da aplicação. Testes injetam uma `Esteira` já montada (com modelo falso)."""
    config = config or carregar_config()

    @asynccontextmanager
    async def ciclo_de_vida(app: FastAPI) -> AsyncIterator[None]:
        configurar_logs(config.log_nivel, config.log_arquivo)
        app.state.esteira = esteira or criar_esteira(config)
        if not config.chave_api_presente and esteira is None:
            log.warning("GOOGLE_API_KEY ausente: o agente extrator não conseguirá chamar o modelo")
        log.info("esteira no ar", extra={"modelo": config.modelo, "porta": config.porta})
        yield
        await app.state.esteira.fechar()

    app = FastAPI(
        title="Esteira de acessos da Nimbus",
        description="Pedido do RH em texto livre vira exatamente os acessos da política.",
        lifespan=ciclo_de_vida,
    )

    def _nao_autorizado(request: Request) -> bool:
        """Autenticação opt-in: só vale se ESTEIRA_API_KEY estiver definida. /saude fica aberta."""
        if not config.api_chave or request.url.path == "/saude":
            return False
        enviada = request.headers.get("x-api-key", "")
        return not hmac.compare_digest(enviada.encode(), config.api_chave.encode())

    @app.middleware("http")
    async def correlacao(request: Request, chamar: Any) -> Response:
        requisicao_id_ctx.set(request.headers.get("x-request-id") or uuid.uuid4().hex[:12])
        pedido_id_ctx.set(None)
        inicio = time.perf_counter()
        if _nao_autorizado(request):
            resposta = JSONResponse(status_code=401, content={"erro": "chave de API ausente ou inválida"})
        else:
            resposta = await chamar(request)
        resposta.headers["x-request-id"] = requisicao_id_ctx.get() or ""
        log.info(
            "requisição",
            extra={
                "metodo": request.method,
                "caminho": request.url.path,
                "status": resposta.status_code,
                "duracao_ms": round((time.perf_counter() - inicio) * 1000),
            },
        )
        return resposta

    def _servico(request: Request) -> Esteira:
        return request.app.state.esteira  # type: ignore[no-any-return]

    @app.exception_handler(PedidoNaoEncontrado)
    async def _nao_encontrado(request: Request, exc: PedidoNaoEncontrado) -> JSONResponse:
        return JSONResponse(status_code=404, content={"erro": "pedido não encontrado"})

    @app.exception_handler(PendenciaInvalida)
    async def _pendencia_invalida(request: Request, exc: PendenciaInvalida) -> JSONResponse:
        return JSONResponse(status_code=409, content={"erro": "não existe pendência aberta com esse id nesse pedido"})

    @app.exception_handler(RespostaInvalida)
    async def _resposta_invalida(request: Request, exc: RespostaInvalida) -> JSONResponse:
        return JSONResponse(status_code=422, content={"erro": str(exc)})

    @app.post("/pedidos", status_code=201)
    async def abrir_pedido(corpo: NovoPedido, request: Request) -> dict[str, Any]:
        return await _servico(request).abrir(corpo.texto.strip())

    @app.post("/pedidos/{pedido_id}/respostas")
    async def responder(pedido_id: str, corpo: NovaResposta, request: Request) -> dict[str, Any]:
        return await _servico(request).responder(pedido_id, corpo.pendencia_id, corpo.resposta)

    @app.get("/pedidos/{pedido_id}")
    async def consultar_pedido(pedido_id: str, request: Request) -> dict[str, Any]:
        return _servico(request).consultar(pedido_id)

    @app.get("/pedidos/{pedido_id}/trilha")
    async def trilha(pedido_id: str, request: Request) -> list[dict[str, Any]]:
        return _servico(request).trilha(pedido_id)

    @app.get("/saude")
    async def saude(request: Request) -> dict[str, Any]:
        return {"situacao": "ok", "modelo": config.modelo, "chave_api_configurada": config.chave_api_presente}

    @app.get("/metricas")
    async def metricas(request: Request) -> dict[str, Any]:
        return _servico(request).repo.metricas()

    return app


def main() -> None:
    config = carregar_config()
    print(f"Esteira de acessos em http://localhost:{config.porta}  (docs em /docs)")
    uvicorn.run(criar_app(config), host=config.host, port=config.porta, log_level="warning")


if __name__ == "__main__":
    main()
