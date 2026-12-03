"""Clientes dos quatro sistemas da Nimbus, com idempotência e repetição segura (Garantia 3).

Princípio: **nunca repetir uma escrita às cegas**. Os sistemas falham de duas
formas: `503` (nada foi aplicado) e `504` (o efeito foi aplicado e a resposta
se perdeu). Diante de qualquer falha, a resposta não diz se o efeito existe,
então toda tentativa começa verificando o estado real do sistema por uma
consulta (que nunca falha injetada) e só escreve se o recurso ainda não está lá:

    repita até N vezes:
        se o recurso já está no estado desejado -> pronto (nada a escrever)
        escreve
        se a resposta foi sucesso -> pronto
        senão espera (backoff) e volta ao início, reverificando

Com isso, `504` com efeito aplicado vira "já existia" na tentativa seguinte, e
nenhum sistema chega a registrar o efeito `duplicado`. Camadas extras de defesa:

- chat: além da verificação, envia `Idempotency-Key` determinística
  (`pedido:canal:email`), de modo que até uma corrida seria absorvida;
- e-mail: `409` é tratado como sucesso (a conta já existe);
- nuvem: sem chave de idempotência, só a verificação protege. É o caso crítico.

Toda chamada HTTP deixa uma linha na trilha de auditoria (`sistema.chamada`).
"""

from __future__ import annotations

import asyncio
import random
import re
import time
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import quote

import httpx

from esteira.config import Config
from esteira.observabilidade import obter_logger
from esteira.repositorio import Repositorio

log = obter_logger("sistemas")

PADRAO_EMAIL = re.compile(r"^[^@\s/]+@[^@\s/]+$")
PADRAO_RECURSO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-]{0,99}$")


class ErroSistema(Exception):
    """Um sistema não chegou ao estado desejado dentro do limite de tentativas."""


def _seguro(valor: str) -> str:
    """Valida e codifica um valor que vai para o caminho da URL (evita injeção de caminho)."""
    if not PADRAO_RECURSO.match(valor) and not PADRAO_EMAIL.match(valor):
        raise ValueError(f"valor inválido para uso em URL: {valor!r}")
    return quote(valor, safe="")


class ClienteSistemas:
    def __init__(
        self,
        config: Config,
        repositorio: Repositorio,
        *,
        cliente_http: httpx.AsyncClient | None = None,
    ) -> None:
        self._cfg = config
        self._repo = repositorio
        self._http = cliente_http or httpx.AsyncClient(
            base_url=config.sistemas_url, timeout=config.timeout_http_s
        )

    async def fechar(self) -> None:
        await self._http.aclose()

    # Baixo nível: uma chamada HTTP, sempre registrada na trilha

    async def _chamar(
        self,
        pedido_id: str,
        sistema: str,
        operacao: str,
        metodo: str,
        caminho: str,
        *,
        corpo: dict[str, Any] | None = None,
        cabecalhos: dict[str, str] | None = None,
        tentativa: int = 1,
    ) -> httpx.Response | None:
        """Faz a chamada. Devolve None em erro de rede/timeout (tratado como falha transitória)."""
        inicio = time.perf_counter()
        resposta: httpx.Response | None = None
        erro: str | None = None
        try:
            resposta = await self._http.request(metodo, caminho, json=corpo, headers=cabecalhos)
        except httpx.HTTPError as exc:
            erro = f"{type(exc).__name__}: {exc}"
        duracao_ms = round((time.perf_counter() - inicio) * 1000)
        status = resposta.status_code if resposta is not None else None
        if resposta is None:
            resultado = "erro_rede"
        elif status is not None and status >= 500:
            resultado = "erro_transitorio"
        elif status is not None and status >= 400 and status != 404 and status != 409:
            resultado = "erro"
        else:
            resultado = "ok"
        self._repo.registrar(
            pedido_id,
            "sistema.chamada",
            {
                "sistema": sistema,
                "operacao": operacao,
                "metodo": metodo,
                "caminho": caminho,
                "status": status,
                "resultado": resultado,
                "tentativa": tentativa,
                "duracao_ms": duracao_ms,
                **({"erro": erro} if erro else {}),
            },
        )
        log.info(
            "chamada aos sistemas",
            extra={"sistema": sistema, "operacao": operacao, "status": status, "tentativa": tentativa},
        )
        return resposta

    async def _espera(self, tentativa: int) -> None:
        atraso = min(self._cfg.espera_max_s, self._cfg.espera_inicial_s * (2 ** (tentativa - 1)))
        await asyncio.sleep(atraso * random.uniform(0.8, 1.2))  # noqa: S311  # nosec B311 (jitter, não é criptografia)

    # Laços genéricos de convergência

    async def _convergir(
        self,
        pedido_id: str,
        sistema: str,
        recurso: str,
        *,
        no_estado_desejado: Callable[[int], Awaitable[bool | None]],
        aplicar: Callable[[int], Awaitable[httpx.Response | None]],
        aceitos: set[int],
    ) -> str:
        """Repete (verificar -> aplicar) até o sistema estar no estado desejado.

        `no_estado_desejado` devolve None se a consulta falhou (conta como tentativa perdida).
        Devolve "ja_no_estado" quando nada precisou ser escrito e "aplicado" quando a escrita funcionou.
        """
        for tentativa in range(1, self._cfg.tentativas_max + 1):
            presente = await no_estado_desejado(tentativa)
            if presente:
                if tentativa == 1:
                    log.info("recurso já no estado desejado", extra={"sistema": sistema, "recurso": recurso})
                    return "ja_no_estado"
                # Chegamos aqui depois de uma falha: o efeito tinha sido aplicado mesmo assim.
                log.info(
                    "recuperado após falha: efeito já aplicado",
                    extra={"sistema": sistema, "recurso": recurso, "tentativa": tentativa},
                )
                return "aplicado"
            if presente is None:
                await self._espera(tentativa)
                continue
            resposta = await aplicar(tentativa)
            if resposta is not None and resposta.status_code in aceitos:
                return "aplicado"
            if resposta is not None and 400 <= resposta.status_code < 500 and resposta.status_code not in aceitos:
                raise ErroSistema(f"{sistema}: {recurso} recusado com {resposta.status_code}: {resposta.text[:200]}")
            await self._espera(tentativa)
        raise ErroSistema(f"{sistema}: {recurso} não convergiu após {self._cfg.tentativas_max} tentativas")

    # E-mail

    async def garantir_email(self, pedido_id: str, email: str) -> str:
        if not PADRAO_EMAIL.match(email):
            raise ValueError(f"e-mail inválido: {email!r}")

        async def presente(t: int) -> bool | None:
            r = await self._chamar(pedido_id, "email", "listar_contas", "GET", "/email/contas", tentativa=t)
            return None if r is None or r.status_code != 200 else email in r.json()["contas"]

        async def aplicar(t: int) -> httpx.Response | None:
            return await self._chamar(
                pedido_id, "email", "criar_conta", "POST", "/email/contas", corpo={"email": email}, tentativa=t
            )

        return await self._convergir(
            pedido_id, "email", email, no_estado_desejado=presente, aplicar=aplicar, aceitos={201, 409}
        )

    async def remover_email(self, pedido_id: str, email: str) -> str:
        async def ausente(t: int) -> bool | None:
            r = await self._chamar(pedido_id, "email", "listar_contas", "GET", "/email/contas", tentativa=t)
            return None if r is None or r.status_code != 200 else email not in r.json()["contas"]

        async def aplicar(t: int) -> httpx.Response | None:
            return await self._chamar(
                pedido_id, "email", "remover_conta", "DELETE", f"/email/contas/{_seguro(email)}", tentativa=t
            )

        return await self._convergir(
            pedido_id, "email", email, no_estado_desejado=ausente, aplicar=aplicar, aceitos={204, 404}
        )

    # GitHub

    async def _membros_github(self, pedido_id: str, time_: str, t: int) -> set[str] | None:
        r = await self._chamar(
            pedido_id, "github", "listar_membros", "GET", f"/github/times/{_seguro(time_)}/membros", tentativa=t
        )
        return None if r is None or r.status_code != 200 else set(r.json()["membros"])

    async def garantir_github(self, pedido_id: str, time_: str, email: str) -> str:
        async def presente(t: int) -> bool | None:
            membros = await self._membros_github(pedido_id, time_, t)
            return None if membros is None else email in membros

        async def aplicar(t: int) -> httpx.Response | None:
            return await self._chamar(
                pedido_id,
                "github",
                "adicionar_membro",
                "PUT",
                f"/github/times/{_seguro(time_)}/membros/{_seguro(email)}",
                tentativa=t,
            )

        return await self._convergir(
            pedido_id, "github", f"{time_}:{email}", no_estado_desejado=presente, aplicar=aplicar, aceitos={200}
        )

    async def remover_github(self, pedido_id: str, time_: str, email: str) -> str:
        async def ausente(t: int) -> bool | None:
            membros = await self._membros_github(pedido_id, time_, t)
            return None if membros is None else email not in membros

        async def aplicar(t: int) -> httpx.Response | None:
            return await self._chamar(
                pedido_id,
                "github",
                "remover_membro",
                "DELETE",
                f"/github/times/{_seguro(time_)}/membros/{_seguro(email)}",
                tentativa=t,
            )

        return await self._convergir(
            pedido_id, "github", f"{time_}:{email}", no_estado_desejado=ausente, aplicar=aplicar, aceitos={204}
        )

    # Chat

    async def _registros_chat(self, pedido_id: str, canal: str, email: str, t: int) -> int | None:
        r = await self._chamar(
            pedido_id, "chat", "listar_membros", "GET", f"/chat/canais/{_seguro(canal)}/membros", tentativa=t
        )
        if r is None or r.status_code != 200:
            return None
        return sum(1 for reg in r.json()["registros"] if reg["email"] == email)

    async def garantir_chat(self, pedido_id: str, canal: str, email: str) -> str:
        chave = f"{pedido_id}:{canal}:{email}"

        async def presente(t: int) -> bool | None:
            n = await self._registros_chat(pedido_id, canal, email, t)
            return None if n is None else n >= 1

        async def aplicar(t: int) -> httpx.Response | None:
            return await self._chamar(
                pedido_id,
                "chat",
                "adicionar_membro",
                "POST",
                f"/chat/canais/{_seguro(canal)}/membros",
                corpo={"email": email},
                cabecalhos={"Idempotency-Key": chave},
                tentativa=t,
            )

        return await self._convergir(
            pedido_id, "chat", f"{canal}:{email}", no_estado_desejado=presente, aplicar=aplicar, aceitos={200, 201}
        )

    async def remover_chat(self, pedido_id: str, canal: str, email: str) -> str:
        async def ausente(t: int) -> bool | None:
            n = await self._registros_chat(pedido_id, canal, email, t)
            return None if n is None else n == 0

        async def aplicar(t: int) -> httpx.Response | None:
            return await self._chamar(
                pedido_id,
                "chat",
                "remover_membro",
                "DELETE",
                f"/chat/canais/{_seguro(canal)}/membros/{_seguro(email)}",
                tentativa=t,
            )

        return await self._convergir(
            pedido_id, "chat", f"{canal}:{email}", no_estado_desejado=ausente, aplicar=aplicar, aceitos={204}
        )

    # Nuvem

    async def _atribuicoes(self, pedido_id: str, email: str, t: int) -> list[dict[str, Any]] | None:
        r = await self._chamar(
            pedido_id, "nuvem", "listar_atribuicoes", "GET", f"/nuvem/papeis?email={quote(email, safe='')}", tentativa=t
        )
        return None if r is None or r.status_code != 200 else list(r.json()["atribuicoes"])

    async def garantir_papel(self, pedido_id: str, email: str, papel: str) -> str:
        async def presente(t: int) -> bool | None:
            atribuicoes = await self._atribuicoes(pedido_id, email, t)
            return None if atribuicoes is None else any(a["papel"] == papel for a in atribuicoes)

        async def aplicar(t: int) -> httpx.Response | None:
            return await self._chamar(
                pedido_id,
                "nuvem",
                "atribuir_papel",
                "POST",
                "/nuvem/papeis",
                corpo={"email": email, "papel": papel},
                tentativa=t,
            )

        return await self._convergir(
            pedido_id, "nuvem", f"{papel}:{email}", no_estado_desejado=presente, aplicar=aplicar, aceitos={201}
        )

    async def remover_papeis(self, pedido_id: str, email: str) -> list[str]:
        """Remove todas as atribuições da pessoa. Devolve os papéis que tinha."""
        removidos: list[str] = []
        for tentativa in range(1, self._cfg.tentativas_max + 1):
            atribuicoes = await self._atribuicoes(pedido_id, email, tentativa)
            if atribuicoes is None:
                await self._espera(tentativa)
                continue
            if not atribuicoes:
                return sorted(set(removidos))
            for atribuicao in atribuicoes:
                resposta = await self._chamar(
                    pedido_id,
                    "nuvem",
                    "remover_atribuicao",
                    "DELETE",
                    f"/nuvem/papeis/{_seguro(atribuicao['id'])}",
                    tentativa=tentativa,
                )
                if resposta is not None and resposta.status_code in (204, 404):
                    removidos.append(atribuicao["papel"])
            await self._espera(tentativa)  # reverifica na volta do laço: pode ter sobrado alguma
        raise ErroSistema(f"nuvem: atribuições de {email} não zeraram após {self._cfg.tentativas_max} tentativas")

    # Consulta consolidada (reconciliação final)

    async def estado_pessoa(
        self, pedido_id: str, email: str, universo: dict[str, list[str]]
    ) -> dict[str, Any]:
        """Lê o estado real da pessoa nos quatro sistemas (só leituras)."""
        contas = await self._chamar(pedido_id, "email", "listar_contas", "GET", "/email/contas")
        email_ok = bool(contas is not None and contas.status_code == 200 and email in contas.json()["contas"])
        times: list[str] = []
        for time_ in universo.get("github", []):
            membros = await self._membros_github(pedido_id, time_, 1)
            if membros and email in membros:
                times.append(time_)
        canais: dict[str, int] = {}
        for canal in universo.get("chat", []):
            n = await self._registros_chat(pedido_id, canal, email, 1)
            if n:
                canais[canal] = n
        papeis: dict[str, int] = {}
        for a in await self._atribuicoes(pedido_id, email, 1) or []:
            papeis[a["papel"]] = papeis.get(a["papel"], 0) + 1
        return {"email": email_ok, "github": sorted(times), "chat": canais, "nuvem": papeis}
