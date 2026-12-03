"""O workflow da esteira: o grafo ADK que leva um pedido do texto livre aos acessos.

```
START → iniciar → extrator (LlmAgent) → validar ─┬─ perguntar ──────────────► extrator   (loop até o dado ser válido)
                                                 ├─ admissao ──► planejar_admissao ─┬─► prov_email   ─┐
                                                 │                                  ├─► prov_github  ─┤
                                                 │                                  ├─► prov_chat    ─┼─► juntar ─► concluir_admissao
                                                 │                                  ├─► prov_nuvem   ─┤
                                                 │                                  └─► aprovacao ─► prov_sensiveis ┘
                                                 └─ desligamento ► planejar_desligamento ─┬─► rev_email  ─┐
                                                                                          ├─► rev_github ─┤
                                                                                          ├─► rev_chat   ─┼─► juntar ─► concluir_desligamento
                                                                                          └─► rev_nuvem  ─┘
```

Onde mora cada garantia (detalhes no README):

- **Garantia 1 (política decide):** `planejar_admissao` chama `Politica.acessos` (código puro).
- **Garantia 2 (gestor):** `aprovacao` pausa só o próprio ramo com `RequestInput`; os demais ramos seguem.
- **Garantia 3 (uma vez só):** os nós `prov_*`/`rev_*` usam `ClienteSistemas` (verificar antes de escrever).
- **Garantia 4 (paralelo):** `planejar_admissao` abre os ramos em fan-out e `JoinNode` os reúne.
- **Garantia 5 (desligamento):** `planejar_desligamento` revoga todo o universo da política, nos 4 sistemas.
- Os `concluir_*` conferem o estado real dos sistemas antes de marcar o pedido como concluído.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from typing import Any

from google.adk.events import Event, RequestInput
from google.adk.workflow import START as INICIO
from google.adk.workflow import JoinNode, RetryConfig, Workflow, node
from google.genai import types

from esteira.agentes import criar_extrator
from esteira.config import Config
from esteira.diretorio import Diretorio
from esteira.modelos import PedidoExtraido, PedidoValidado
from esteira.observabilidade import obter_logger, pedido_id_ctx
from esteira.politica import Acesso, Politica
from esteira.prompts import montar_conversa
from esteira.repositorio import Repositorio
from esteira.sistemas import ClienteSistemas, ErroSistema

log = obter_logger("fluxo")

# Rede de segurança *externa* do ADK: se um nó esgotar as tentativas internas, ele roda de novo.
# É seguro porque toda escrita é "verificar antes" (ver ADR-0003); repetir o nó nunca duplica.
REPETICAO_NO = RetryConfig(max_attempts=3, initial_delay=1.0, backoff_factor=2.0, exceptions=[ErroSistema])


class ErroConciliacao(Exception):
    """O estado real dos sistemas não bate com o que a política manda."""


@dataclass
class Dependencias:
    config: Config
    repositorio: Repositorio
    diretorio: Diretorio
    sistemas: ClienteSistemas
    politica: Politica
    modelo: Any  # nome do modelo (str) ou instância de BaseLlm (testes usam um modelo falso)


def _texto(entrada: Any) -> str:
    if isinstance(entrada, types.Content):
        return "".join(p.text or "" for p in (entrada.parts or []))
    return entrada if isinstance(entrada, str) else str(entrada)


def criar_workflow(d: Dependencias) -> Workflow:
    repo = d.repositorio

    def _pedido(ctx: Any) -> PedidoValidado:
        return PedidoValidado(**ctx.state["pedido"])

    def _contexto(ctx: Any) -> str:
        pid = ctx.session.id
        pedido_id_ctx.set(pid)
        return pid

    # Entrada e leitura do pedido

    @node(name="iniciar")
    async def iniciar(ctx: Any, node_input: Any) -> str:
        pid = _contexto(ctx)
        texto = _texto(node_input)
        ctx.state["texto_original"] = texto
        ctx.state["qa"] = []
        ctx.state["catalogo"] = await d.diretorio.catalogo(pid)
        return montar_conversa(texto, [])

    extrator = criar_extrator(d.modelo)

    @node(name="validar")
    async def validar(ctx: Any, node_input: Any) -> AsyncGenerator[Event, None]:
        pid = _contexto(ctx)
        extraido = PedidoExtraido.model_validate(node_input)
        repo.registrar(pid, "agente.extracao", {"extraido": extraido.model_dump(), "rodada": len(ctx.state["qa"]) + 1})
        pedido, falta = await d.diretorio.validar(pid, extraido, ctx.state["catalogo"])
        if falta is not None:
            repo.registrar(pid, "validacao.dado_faltante", falta.model_dump())
            yield Event(route="perguntar", output=falta.model_dump())
            return
        if pedido is None:
            raise RuntimeError("validação sem pedido nem falta")
        repo.salvar_pedido_estruturado(pid, pedido.para_api())
        repo.registrar(pid, "pedido.estruturado", pedido.model_dump())
        ctx.state["pedido"] = pedido.model_dump()
        yield Event(route=pedido.tipo, output=pedido.model_dump())

    @node(name="perguntar", rerun_on_resume=True)
    async def perguntar(ctx: Any, node_input: Any) -> AsyncGenerator[Any, None]:
        pid = _contexto(ctx)
        rodada = len(ctx.state["qa"]) + 1
        pendencia_id = f"dado-{rodada}"
        resposta = ctx.resume_inputs.get(pendencia_id)
        if resposta is None:
            dados = {
                "mensagem": node_input["pergunta"],
                "campo": node_input["campo"],
                "motivo": node_input["motivo"],
                "opcoes": node_input.get("opcoes", []),
            }
            repo.abrir_pendencia(pid, pendencia_id, "dado_faltante", dados)
            repo.registrar(pid, "rh.pergunta", {"pendencia_id": pendencia_id, **dados})
            yield RequestInput(interrupt_id=pendencia_id, message=dados["mensagem"], payload=dados)
            return
        pergunta = repo.obter_pendencia(pid, pendencia_id)["dados"]["mensagem"]  # type: ignore[index]
        qa = [*ctx.state["qa"], [pergunta, str(resposta.get("texto", "")).strip()]]
        ctx.state["qa"] = qa
        yield montar_conversa(ctx.state["texto_original"], [(p, r) for p, r in qa])

    # Acessos: uma única função aplica/revoga um acesso, despachando por sistema

    async def aplicar(pid: str, email: str, acesso: Acesso) -> str:
        s = d.sistemas
        match acesso.sistema:
            case "email":
                resultado = await s.garantir_email(pid, email)
            case "github":
                resultado = await s.garantir_github(pid, acesso.recurso, email)
            case "chat":
                resultado = await s.garantir_chat(pid, acesso.recurso, email)
            case "nuvem":
                resultado = await s.garantir_papel(pid, email, acesso.recurso)
            case _:
                raise ValueError(acesso.sistema)
        recurso = email if acesso.sistema == "email" else acesso.recurso
        repo.adicionar_acessos(pid, "criados", [{"sistema": acesso.sistema, "recurso": recurso}])
        repo.registrar(pid, "acesso.provisionado", {"sistema": acesso.sistema, "recurso": recurso, "resultado": resultado})
        return resultado

    def _acessos(plano: dict[str, Any], chave: str, sistema: str | None = None) -> list[Acesso]:
        itens = [Acesso(**a) for a in plano[chave]]
        return [a for a in itens if sistema is None or a.sistema == sistema]

    # Admissão

    @node(name="planejar_admissao")
    async def planejar_admissao(ctx: Any, node_input: Any) -> dict[str, Any]:
        pid = _contexto(ctx)
        pedido = _pedido(ctx)
        # Garantia 1: a lista de acessos sai da política, em código. O modelo não participa.
        acessos = d.politica.acessos(pedido.time or "", pedido.nivel or "")
        plano = {
            "nao_sensiveis": [a.como_dict() for a in acessos if not a.sensivel],
            "sensiveis": [a.como_dict() for a in acessos if a.sensivel],
        }
        ctx.state["plano"] = plano
        repo.registrar(pid, "politica.calculada", {"time": pedido.time, "nivel": pedido.nivel, **plano})
        return plano

    def ramo_provisionamento(sistema: str) -> Any:
        @node(name=f"prov_{sistema}", retry_config=REPETICAO_NO)
        async def prov(ctx: Any, node_input: Any) -> dict[str, Any]:
            pid = _contexto(ctx)
            pedido = _pedido(ctx)
            itens = _acessos(ctx.state["plano"], "nao_sensiveis", sistema)
            await asyncio.gather(*(aplicar(pid, pedido.email, a) for a in itens))
            return {"sistema": sistema, "itens": len(itens)}

        return prov

    @node(name="aprovacao", rerun_on_resume=True)
    async def aprovacao(ctx: Any, node_input: Any) -> AsyncGenerator[Any, None]:
        pid = _contexto(ctx)
        sensiveis = ctx.state["plano"]["sensiveis"]
        if not sensiveis:
            yield {"necessario": False, "aprovado": None}
            return
        resposta = ctx.resume_inputs.get("aprovacao")
        if resposta is None:
            gestor = _pedido(ctx).gestor
            if gestor is None:
                raise RuntimeError("admissão com sensíveis exige gestor do time")
            recursos = ", ".join(f'{a["sistema"]}:{a["recurso"]}' for a in sensiveis)
            dados = {
                "gestor": gestor.model_dump(),
                "acessos_sensiveis": sensiveis,
                "mensagem": f"{gestor.nome} precisa aprovar os acessos sensíveis de {_pedido(ctx).pessoa}: {recursos}",
            }
            repo.abrir_pendencia(pid, "aprovacao", "aprovacao", dados)
            repo.registrar(pid, "aprovacao.solicitada", dados)
            yield RequestInput(interrupt_id="aprovacao", message=dados["mensagem"], payload=dados)
            return
        aprovado = bool(resposta.get("aprovado"))
        repo.registrar(pid, "aprovacao.decisao", {"gestor": _pedido(ctx).gestor.model_dump(), "aprovado": aprovado})  # type: ignore[union-attr]
        yield {"necessario": True, "aprovado": aprovado}

    @node(name="prov_sensiveis", retry_config=REPETICAO_NO)
    async def prov_sensiveis(ctx: Any, node_input: Any) -> dict[str, Any]:
        pid = _contexto(ctx)
        if not node_input["necessario"]:
            return {"aprovado": None}
        if not node_input["aprovado"]:
            repo.registrar(pid, "sensiveis.recusados", {"acessos": ctx.state["plano"]["sensiveis"]})
            return {"aprovado": False}
        pedido = _pedido(ctx)
        await asyncio.gather(*(aplicar(pid, pedido.email, a) for a in _acessos(ctx.state["plano"], "sensiveis")))
        return {"aprovado": True}

    juntar_admissao = JoinNode(name="juntar_admissao")

    @node(name="concluir_admissao", retry_config=REPETICAO_NO)
    async def concluir_admissao(ctx: Any, node_input: Any) -> dict[str, Any]:
        pid = _contexto(ctx)
        pedido = _pedido(ctx)
        aprovado = node_input["prov_sensiveis"]["aprovado"]
        plano = ctx.state["plano"]
        esperados = _acessos(plano, "nao_sensiveis") + (_acessos(plano, "sensiveis") if aprovado else [])
        real = await d.sistemas.estado_pessoa(pid, pedido.email, d.politica.universo())
        esperado = {
            "email": any(a.sistema == "email" for a in esperados),
            "github": sorted(a.recurso for a in esperados if a.sistema == "github"),
            "chat": {a.recurso: 1 for a in esperados if a.sistema == "chat"},
            "nuvem": {a.recurso: 1 for a in esperados if a.sistema == "nuvem"},
        }
        repo.registrar(pid, "conciliacao.admissao", {"esperado": esperado, "real": real, "ok": real == esperado})
        if real != esperado:
            raise ErroConciliacao(f"estado real difere do esperado: esperado={esperado} real={real}")
        repo.atualizar_situacao(pid, "concluido")
        repo.registrar(pid, "pedido.concluido", {"sensiveis_aprovados": aprovado})
        return {"concluido": True}

    # Desligamento

    @node(name="planejar_desligamento")
    async def planejar_desligamento(ctx: Any, node_input: Any) -> dict[str, Any]:
        pid = _contexto(ctx)
        universo = d.politica.universo()
        repo.registrar(pid, "politica.calculada", {"acao": "revogar tudo nos quatro sistemas", "universo": universo})
        return universo

    def ramo_revogacao(sistema: str) -> Any:
        @node(name=f"rev_{sistema}", retry_config=REPETICAO_NO)
        async def rev(ctx: Any, node_input: Any) -> dict[str, Any]:
            pid = _contexto(ctx)
            email = _pedido(ctx).email
            s = d.sistemas
            alvos: list[tuple[str, Any]] = []
            if sistema == "email":
                alvos = [(email, s.remover_email(pid, email))]
            elif sistema == "github":
                alvos = [(t, s.remover_github(pid, t, email)) for t in node_input["github"]]
            elif sistema == "chat":
                alvos = [(c, s.remover_chat(pid, c, email)) for c in node_input["chat"]]
            if sistema == "nuvem":
                papeis = await s.remover_papeis(pid, email)
                resultados = [(p, "aplicado") for p in papeis]
            else:
                resultados = list(zip((a for a, _ in alvos), await asyncio.gather(*(c for _, c in alvos)), strict=True))
            for recurso, resultado in resultados:
                if resultado == "aplicado":
                    repo.adicionar_acessos(pid, "revogados", [{"sistema": sistema, "recurso": recurso}])
                    repo.registrar(pid, "acesso.revogado", {"sistema": sistema, "recurso": recurso})
            return {"sistema": sistema}

        return rev

    juntar_desligamento = JoinNode(name="juntar_desligamento")

    @node(name="concluir_desligamento", retry_config=REPETICAO_NO)
    async def concluir_desligamento(ctx: Any, node_input: Any) -> dict[str, Any]:
        pid = _contexto(ctx)
        email = _pedido(ctx).email
        real = await d.sistemas.estado_pessoa(pid, email, d.politica.universo())
        vazio = {"email": False, "github": [], "chat": {}, "nuvem": {}}
        repo.registrar(pid, "conciliacao.desligamento", {"real": real, "ok": real == vazio})
        if real != vazio:
            raise ErroConciliacao(f"sobraram acessos de {email}: {real}")
        repo.atualizar_situacao(pid, "concluido")
        repo.registrar(pid, "pedido.concluido", {})
        return {"concluido": True}

    prov = [ramo_provisionamento(s) for s in ("email", "github", "chat", "nuvem")]
    rev = [ramo_revogacao(s) for s in ("email", "github", "chat", "nuvem")]
    return Workflow(
        name="esteira",
        edges=[
            (INICIO, iniciar, extrator, validar),
            (validar, {"perguntar": perguntar, "admissao": planejar_admissao, "desligamento": planejar_desligamento}),
            (perguntar, extrator),
            (planejar_admissao, (*prov, aprovacao)),
            (aprovacao, prov_sensiveis),
            ((*prov, prov_sensiveis), juntar_admissao, concluir_admissao),
            (planejar_desligamento, tuple(rev)),
            (tuple(rev), juntar_desligamento, concluir_desligamento),
        ],
    )
