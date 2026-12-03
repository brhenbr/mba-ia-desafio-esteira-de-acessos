"""Política de acessos aplicada em código (Garantia 1).

Este módulo é puramente determinístico: dado (time, nível) ele devolve a lista
exata de acessos, somando `todos` + bloco do time + bloco do nível, e marca
quais são sensíveis segundo o bloco `sensiveis`. O modelo de linguagem nunca
participa desta decisão: ele só alimenta os valores de entrada, e mesmo esses
são validados contra o diretório antes de chegar aqui.

Não importa nada de `nimbus/`: a política é lida diretamente de
`dados/politica.json`, que é dado de entrada do desafio.
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SISTEMAS = ("email", "github", "chat", "nuvem")
DOMINIO_EMAIL = "nimbus.dev"

# Tipo de recurso de cada sistema, na ordem em que aparecem na política.
CAMPOS_POLITICA = {
    "github": "times_github",
    "chat": "canais",
    "nuvem": "papeis_nuvem",
}


@dataclass(frozen=True, order=True)
class Acesso:
    """Um acesso previsto pela política: um recurso em um sistema."""

    sistema: str
    recurso: str
    sensivel: bool = False

    def como_dict(self) -> dict[str, Any]:
        return {"sistema": self.sistema, "recurso": self.recurso, "sensivel": self.sensivel}


def _sem_repetir(itens: list[str]) -> list[str]:
    return list(dict.fromkeys(itens))


def _sem_acentos(texto: str) -> str:
    decomposto = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in decomposto if not unicodedata.combining(c))


def gerar_email(nome_completo: str) -> str:
    """Primeiro nome e último sobrenome, minúsculas, sem acentos, `@nimbus.dev`.

    Levanta ValueError quando o nome não tem ao menos nome e sobrenome ou
    quando sobra algo que não seria um e-mail seguro depois de normalizado.
    """
    partes = [p for p in re.split(r"\s+", _sem_acentos(nome_completo).strip().casefold()) if p]
    if len(partes) < 2:
        raise ValueError("o nome precisa ter nome e sobrenome para gerar o e-mail")
    # Apóstrofos e hífens fazem parte do sobrenome, mas não do e-mail.
    primeiro, ultimo = (re.sub(r"[^a-z0-9]", "", p) for p in (partes[0], partes[-1]))
    if not primeiro or not ultimo:
        raise ValueError("o nome contém caracteres que não formam um e-mail válido")
    return f"{primeiro}.{ultimo}@{DOMINIO_EMAIL}"


class Politica:
    """Política carregada de `dados/politica.json`."""

    def __init__(self, dados: dict[str, Any]) -> None:
        self._dados = dados
        sensiveis = dados.get("sensiveis", {})
        self._sensiveis = {
            (sistema, recurso)
            for sistema, campo in CAMPOS_POLITICA.items()
            for recurso in sensiveis.get(campo, [])
        }

    @classmethod
    def carregar(cls, caminho: Path) -> Politica:
        with caminho.open(encoding="utf-8") as arquivo:
            return cls(json.load(arquivo))

    def _camadas(self, time: str, nivel: str) -> list[dict[str, Any]]:
        return [
            self._dados.get("todos", {}),
            self._dados.get("por_time", {}).get(time, {}),
            self._dados.get("por_nivel", {}).get(nivel, {}),
        ]

    def times_conhecidos(self) -> list[str]:
        return list(self._dados.get("por_time", {}))

    def niveis_conhecidos(self) -> list[str]:
        return list(self._dados.get("por_nivel", {}))

    def acessos(self, time: str, nivel: str) -> list[Acesso]:
        """Lista exata de acessos de (time, nível). Levanta KeyError se algum não existir na política."""
        if time not in self._dados.get("por_time", {}):
            raise KeyError(f"time sem regra na política: {time}")
        if nivel not in self._dados.get("por_nivel", {}):
            raise KeyError(f"nível sem regra na política: {nivel}")
        camadas = self._camadas(time, nivel)
        resultado: list[Acesso] = []
        if any(camada.get("email", False) for camada in camadas):
            resultado.append(Acesso("email", "conta"))
        for sistema, campo in CAMPOS_POLITICA.items():
            recursos = _sem_repetir([r for camada in camadas for r in camada.get(campo, [])])
            resultado.extend(Acesso(sistema, r, (sistema, r) in self._sensiveis) for r in recursos)
        return resultado

    def universo(self) -> dict[str, list[str]]:
        """Todo recurso que a política pode conceder, por sistema (usado no desligamento)."""
        blocos = [self._dados.get("todos", {})]
        blocos += list(self._dados.get("por_time", {}).values())
        blocos += list(self._dados.get("por_nivel", {}).values())
        blocos.append(self._dados.get("sensiveis", {}))
        return {
            sistema: _sem_repetir([r for bloco in blocos for r in bloco.get(campo, [])])
            for sistema, campo in CAMPOS_POLITICA.items()
        }
