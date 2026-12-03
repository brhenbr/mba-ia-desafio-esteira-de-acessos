"""Acesso ao diretório da Nimbus **somente via servidor MCP** e validação do pedido extraído.

O diretório nunca é lido direto do arquivo de dados: toda consulta passa
pelas ferramentas MCP (`listar_times`, `consultar_time`, `listar_cargos`,
`consultar_colaborador`), o que deixa evidência em `var/diretorio-consultas.log`
e na trilha do pedido (`diretorio.consulta`).

A conferência é feita em código (não pelo modelo): o agente extrai texto, este
módulo decide se time/cargo/nível/pessoa existem e, se não, monta a pergunta ao RH.
"""

from __future__ import annotations

import time as relogio
import unicodedata
from typing import Any

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from esteira.modelos import Falta, Gestor, PedidoExtraido, PedidoValidado
from esteira.observabilidade import obter_logger
from esteira.politica import gerar_email
from esteira.repositorio import Repositorio

log = obter_logger("diretorio")


class ErroDiretorio(Exception):
    """O diretório MCP está inacessível ou respondeu erro."""


def normalizar(texto: str) -> str:
    decomposto = unicodedata.normalize("NFKD", texto.strip().casefold())
    return "".join(c for c in decomposto if not unicodedata.combining(c))


class Diretorio:
    def __init__(self, url: str, repositorio: Repositorio, *, timeout_s: float = 15.0) -> None:
        self._url = url
        self._repo = repositorio
        # Um cliente HTTP reutilizado: criar um por consulta custa ~1 s no Windows (certificados).
        self._http = httpx.AsyncClient(timeout=timeout_s)

    async def fechar(self) -> None:
        await self._http.aclose()

    async def _chamar(self, pedido_id: str, ferramenta: str, argumentos: dict[str, Any]) -> dict[str, Any]:
        inicio = relogio.perf_counter()
        try:
            async with (
                streamable_http_client(self._url, http_client=self._http) as (leitura, escrita, _),
                ClientSession(leitura, escrita) as sessao,
            ):
                await sessao.initialize()
                resultado = await sessao.call_tool(ferramenta, argumentos)
        except Exception as exc:
            self._repo.registrar(pedido_id, "diretorio.consulta", {"ferramenta": ferramenta, "argumentos": argumentos, "erro": str(exc)[:300]})
            raise ErroDiretorio(f"falha ao consultar o diretório ({ferramenta}): {exc}") from exc
        if resultado.isError or resultado.structuredContent is None:
            raise ErroDiretorio(f"diretório respondeu erro em {ferramenta}")
        dados = dict(resultado.structuredContent)
        self._repo.registrar(
            pedido_id,
            "diretorio.consulta",
            {
                "ferramenta": ferramenta,
                "argumentos": argumentos,
                "encontrado": dados.get("encontrado"),
                "duracao_ms": round((relogio.perf_counter() - inicio) * 1000),
            },
        )
        log.info("consulta ao diretório", extra={"ferramenta": ferramenta, "argumentos": argumentos})
        return dados

    # Consultas

    async def catalogo(self, pedido_id: str) -> dict[str, Any]:
        """Times, cargos e níveis válidos (alimenta o prompt do agente e as mensagens ao RH)."""
        times = (await self._chamar(pedido_id, "listar_times", {}))["times"]
        cargos = await self._chamar(pedido_id, "listar_cargos", {})
        return {"times": times, "cargos": cargos["cargos"], "niveis": cargos["niveis"]}

    async def consultar_time(self, pedido_id: str, nome_ou_id: str) -> dict[str, Any] | None:
        dados = await self._chamar(pedido_id, "consultar_time", {"nome_ou_id": nome_ou_id})
        return dados if dados.get("encontrado") else None

    async def consultar_colaborador(self, pedido_id: str, nome_ou_email: str) -> dict[str, Any] | None:
        dados = await self._chamar(pedido_id, "consultar_colaborador", {"nome_ou_email": nome_ou_email})
        return dados if dados.get("encontrado") else None

    # Validação do pedido extraído

    async def validar(
        self, pedido_id: str, extraido: PedidoExtraido, catalogo: dict[str, Any]
    ) -> tuple[PedidoValidado | None, Falta | None]:
        """Confere o pedido contra o diretório. Devolve (pedido, None) ou (None, primeira falta).

        Pergunta uma coisa por vez, na ordem tipo, pessoa, time, cargo, nível.
        """
        if extraido.tipo is None:
            return None, Falta(
                campo="tipo", motivo="ausente", pergunta="Isso é uma admissão ou um desligamento?", opcoes=["admissao", "desligamento"]
            )
        nome = (extraido.pessoa or "").strip()
        if not nome:
            return None, Falta(campo="pessoa", motivo="ausente", pergunta="Qual é o nome completo da pessoa?")

        if extraido.tipo == "desligamento":
            colaborador = await self.consultar_colaborador(pedido_id, nome)
            if colaborador is None:
                return None, Falta(
                    campo="pessoa",
                    motivo="inexistente",
                    citado=nome,
                    pergunta=f'Não encontrei "{nome}" no diretório. Qual é o nome completo (ou e-mail) de quem será desligado?',
                )
            return PedidoValidado(tipo="desligamento", pessoa=colaborador["nome"], email=colaborador["email"]), None

        try:
            email = gerar_email(nome)
        except ValueError:
            return None, Falta(
                campo="pessoa",
                motivo="incompleto",
                citado=nome,
                pergunta=f'Preciso do nome completo (nome e sobrenome) de "{nome}". Qual é?',
            )

        time_ = await self._resolver_time(pedido_id, extraido)
        if time_ is None:
            citado = extraido.time_citado or extraido.time
            nomes = [t["nome"] for t in catalogo["times"]]
            if citado:
                return None, Falta(
                    campo="time",
                    motivo="inexistente",
                    citado=citado,
                    pergunta=f'O time "{citado}" não existe no diretório. Times disponíveis: {", ".join(nomes)}. Qual é o time de {nome}?',
                    opcoes=nomes,
                )
            return None, Falta(campo="time", motivo="ausente", pergunta=f"Qual é o time de {nome}?", opcoes=nomes)

        cargo = self._resolver_cargo(extraido, catalogo)
        if cargo is None:
            citado = extraido.cargo_citado or extraido.cargo
            nomes = [c["nome"] for c in catalogo["cargos"]]
            if citado:
                return None, Falta(
                    campo="cargo",
                    motivo="inexistente",
                    citado=citado,
                    pergunta=f'O cargo "{citado}" não existe no diretório. Cargos disponíveis: {", ".join(nomes)}. Qual é o cargo de {nome}?',
                    opcoes=nomes,
                )
            return None, Falta(campo="cargo", motivo="ausente", pergunta=f"Qual é o cargo de {nome}?", opcoes=nomes)

        nivel = self._resolver_nivel(extraido, catalogo)
        if nivel is None:
            citado = extraido.nivel_citado or extraido.nivel
            if citado:
                return None, Falta(
                    campo="nivel",
                    motivo="inexistente",
                    citado=citado,
                    pergunta=f'O nível "{citado}" não existe. Níveis disponíveis: {", ".join(catalogo["niveis"])}. Qual é o nível de {nome}?',
                    opcoes=list(catalogo["niveis"]),
                )
            return None, Falta(
                campo="nivel", motivo="ausente", pergunta=f"Qual é o nível de {nome}?", opcoes=list(catalogo["niveis"])
            )

        return (
            PedidoValidado(
                tipo="admissao",
                pessoa=" ".join(nome.split()),
                email=email,
                time=time_["id"],
                cargo=cargo,
                nivel=nivel,
                gestor=Gestor(**time_["gestor"]),
            ),
            None,
        )

    async def _resolver_time(self, pedido_id: str, extraido: PedidoExtraido) -> dict[str, Any] | None:
        for candidato in dict.fromkeys(c for c in (extraido.time, extraido.time_citado) if c and c.strip()):
            achado = await self.consultar_time(pedido_id, candidato)
            if achado:
                return achado
        return None

    @staticmethod
    def _resolver_cargo(extraido: PedidoExtraido, catalogo: dict[str, Any]) -> str | None:
        indice = {}
        for cargo in catalogo["cargos"]:
            indice[normalizar(cargo["id"])] = cargo["id"]
            indice[normalizar(cargo["nome"])] = cargo["id"]
        for candidato in (extraido.cargo, extraido.cargo_citado):
            if candidato and normalizar(candidato) in indice:
                return indice[normalizar(candidato)]
        return None

    @staticmethod
    def _resolver_nivel(extraido: PedidoExtraido, catalogo: dict[str, Any]) -> str | None:
        validos = {normalizar(n): n for n in catalogo["niveis"]}
        for candidato in (extraido.nivel, extraido.nivel_citado):
            if candidato and normalizar(candidato) in validos:
                return validos[normalizar(candidato)]
        return None
