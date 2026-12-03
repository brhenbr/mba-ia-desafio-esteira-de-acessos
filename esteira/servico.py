"""Serviço da esteira: abre pedidos, retoma pendências e consulta o estado.

Fica entre a API HTTP e o workflow ADK. Responsabilidades que *não* são do ADK:

- a regra "responder duas vezes a mesma pendência dá 409" (transição atômica no repositório, ADR-0004);
- converter o resultado de uma execução do workflow em `situacao` + `pendencia` do contrato;
- falhar de forma limpa: qualquer exceção do fluxo vira `situacao = falhou` com o motivo na trilha.
"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass
from typing import Any

from google.adk.apps import App
from google.adk.runners import Runner
from google.adk.sessions.sqlite_session_service import SqliteSessionService
from google.genai import types

from esteira.agentes import AuditoriaPlugin
from esteira.config import Config
from esteira.diretorio import Diretorio
from esteira.fluxo import Dependencias, criar_workflow
from esteira.observabilidade import obter_logger, pedido_id_ctx
from esteira.politica import Politica
from esteira.repositorio import Repositorio
from esteira.sistemas import ClienteSistemas

log = obter_logger("servico")

APP_NAME = "esteira"
USUARIO = "rh"


class PedidoNaoEncontrado(Exception):
    pass


class PendenciaInvalida(Exception):
    """Não existe pendência aberta com esse id nesse pedido (vira 409)."""


class RespostaInvalida(ValueError):
    """O corpo da resposta não serve para o tipo da pendência (vira 422)."""


@dataclass
class Esteira:
    config: Config
    repo: Repositorio
    runner: Runner
    sessoes: SqliteSessionService
    diretorio: Diretorio
    sistemas: ClienteSistemas

    def __post_init__(self) -> None:
        self._travas: dict[str, asyncio.Lock] = {}

    async def fechar(self) -> None:
        await self.sistemas.fechar()
        await self.diretorio.fechar()
        self.repo.fechar()

    # Casos de uso

    async def abrir(self, texto: str) -> dict[str, Any]:
        pedido_id = str(uuid.uuid4())
        pedido_id_ctx.set(pedido_id)
        self.repo.criar_pedido(pedido_id, texto)
        self.repo.registrar(pedido_id, "pedido.recebido", {"texto": texto})
        log.info("pedido recebido", extra={"tamanho_texto": len(texto)})
        await self.sessoes.create_session(app_name=APP_NAME, user_id=USUARIO, session_id=pedido_id)
        await self._executar(pedido_id, types.Content(role="user", parts=[types.Part(text=texto)]))
        return self.consultar(pedido_id)

    async def responder(self, pedido_id: str, pendencia_id: str, resposta: dict[str, Any]) -> dict[str, Any]:
        pedido_id_ctx.set(pedido_id)
        if self.repo.obter_pedido(pedido_id) is None:
            raise PedidoNaoEncontrado(pedido_id)
        pendencia = self.repo.obter_pendencia(pedido_id, pendencia_id)
        if pendencia is None or not pendencia["aberta"]:
            raise PendenciaInvalida(pendencia_id)
        limpa = self._validar_resposta(pendencia["tipo"], resposta)
        # Transição atômica aberta -> respondida. Quem perde a corrida recebe 409 e nada é retomado.
        if not self.repo.fechar_pendencia(pedido_id, pendencia_id, limpa):
            raise PendenciaInvalida(pendencia_id)
        self.repo.registrar(
            pedido_id, "pendencia.respondida", {"pendencia_id": pendencia_id, "tipo": pendencia["tipo"], "resposta": limpa}
        )
        log.info("pendência respondida", extra={"pendencia_id": pendencia_id, "tipo": pendencia["tipo"]})
        self.repo.atualizar_situacao(pedido_id, "processando")
        mensagem = types.Content(
            role="user",
            parts=[
                types.Part(
                    function_response=types.FunctionResponse(id=pendencia_id, name="adk_request_input", response=limpa)
                )
            ],
        )
        await self._executar(pedido_id, mensagem)
        return self.consultar(pedido_id)

    def consultar(self, pedido_id: str) -> dict[str, Any]:
        pedido = self.repo.obter_pedido(pedido_id)
        if pedido is None:
            raise PedidoNaoEncontrado(pedido_id)
        pendencia = self.repo.pendencia_aberta(pedido_id)
        return {
            "pedido_id": pedido_id,
            "situacao": "aguardando_resposta" if pendencia else pedido["situacao"],
            "pendencia": self._pendencia_para_api(pendencia),
            "pedido": pedido["pedido"],
            "acessos": {"criados": pedido["criados"], "revogados": pedido["revogados"]},
        }

    def trilha(self, pedido_id: str) -> list[dict[str, Any]]:
        if self.repo.obter_pedido(pedido_id) is None:
            raise PedidoNaoEncontrado(pedido_id)
        return self.repo.trilha(pedido_id)

    # Internos

    @staticmethod
    def _validar_resposta(tipo: str, resposta: dict[str, Any]) -> dict[str, Any]:
        if tipo == "aprovacao":
            if not isinstance(resposta.get("aprovado"), bool):
                raise RespostaInvalida('a resposta de uma aprovação deve ser {"aprovado": true|false}')
            return {"aprovado": resposta["aprovado"]}
        texto = resposta.get("texto")
        if not isinstance(texto, str) or not texto.strip():
            raise RespostaInvalida('a resposta a uma pergunta do RH deve ser {"texto": "..."}')
        if len(texto) > 1000:
            raise RespostaInvalida("a resposta excede 1000 caracteres")
        return {"texto": texto.strip()}

    @staticmethod
    def _pendencia_para_api(pendencia: dict[str, Any] | None) -> dict[str, Any] | None:
        if pendencia is None:
            return None
        dados = pendencia["dados"]
        base = {"id": pendencia["id"], "tipo": pendencia["tipo"], "mensagem": dados["mensagem"]}
        if pendencia["tipo"] == "aprovacao":
            return {**base, "gestor": dados["gestor"], "acessos_sensiveis": dados["acessos_sensiveis"]}
        return {**base, "campo": dados.get("campo"), "opcoes": dados.get("opcoes", [])}

    async def _executar(self, pedido_id: str, mensagem: types.Content) -> None:
        """Roda (ou retoma) o workflow até concluir ou parar em uma pendência."""
        trava = self._travas.setdefault(pedido_id, asyncio.Lock())
        async with trava:
            try:
                async for _ in self.runner.run_async(user_id=USUARIO, session_id=pedido_id, new_message=mensagem):
                    pass
            except Exception as exc:
                log.exception("o fluxo falhou")
                self.repo.registrar(pedido_id, "pedido.falhou", {"erro": f"{type(exc).__name__}: {str(exc)[:500]}"})
                self.repo.atualizar_situacao(pedido_id, "falhou")
                return
            if self.repo.pendencia_aberta(pedido_id):
                self.repo.atualizar_situacao(pedido_id, "aguardando_resposta")
                self.repo.registrar(pedido_id, "pedido.aguardando_resposta", {})
            elif self.repo.obter_pedido(pedido_id)["situacao"] != "concluido":  # type: ignore[index]
                self.repo.registrar(pedido_id, "pedido.falhou", {"erro": "o fluxo terminou sem concluir nem pendência"})
                self.repo.atualizar_situacao(pedido_id, "falhou")


def criar_esteira(config: Config, *, modelo: Any = None) -> Esteira:
    """Monta repositório, clientes, workflow, Runner e sessões persistentes (SQLite)."""
    repo = Repositorio(config.db_caminho)
    diretorio = Diretorio(config.diretorio_mcp_url, repo)
    sistemas = ClienteSistemas(config, repo)
    politica = Politica.carregar(config.politica_caminho)
    workflow = criar_workflow(Dependencias(config, repo, diretorio, sistemas, politica, modelo or config.modelo))
    sessoes = SqliteSessionService(db_path=str(config.db_caminho.with_name("sessoes.db")))
    runner = Runner(
        app=App(name=APP_NAME, root_agent=workflow, plugins=[AuditoriaPlugin(repo)]), session_service=sessoes
    )
    return Esteira(config, repo, runner, sessoes, diretorio, sistemas)
