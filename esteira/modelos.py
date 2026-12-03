"""Modelos de dados do domínio (Pydantic)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Tipo = Literal["admissao", "desligamento"]


class PedidoExtraido(BaseModel):
    """Saída estruturada do agente extrator: o que o modelo *leu* do texto do RH.

    O modelo só lê. Nada aqui concede acesso: cada campo é conferido no diretório
    (via MCP) e a lista de acessos sai da política, em código. Campos que o texto
    não traz ficam `null`: o modelo nunca deve inventar valor.
    """

    tipo: Tipo | None = Field(default=None, description="admissao ou desligamento; null se o texto não deixar claro")
    pessoa: str | None = Field(default=None, description="nome completo da pessoa citada; null se ausente")
    time: str | None = Field(default=None, description="id do time conforme o catálogo; null se o texto não citar time ou se o time citado não estiver no catálogo")
    time_citado: str | None = Field(default=None, description="time exatamente como o texto cita, mesmo que não exista no catálogo")
    cargo: str | None = Field(default=None, description="id do cargo conforme o catálogo; null se ausente ou fora do catálogo")
    cargo_citado: str | None = Field(default=None, description="cargo exatamente como o texto cita")
    nivel: str | None = Field(default=None, description="junior, pleno ou senior; null se ausente ou fora do catálogo")
    nivel_citado: str | None = Field(default=None, description="nível exatamente como o texto cita")


class Falta(BaseModel):
    """Um dado que impede o pedido de seguir: ausente ou inexistente no diretório."""

    campo: Literal["tipo", "pessoa", "time", "cargo", "nivel"]
    motivo: Literal["ausente", "inexistente", "incompleto"]
    citado: str | None = None
    pergunta: str
    opcoes: list[str] = Field(default_factory=list)


class Gestor(BaseModel):
    id: str
    nome: str
    email: str


class PedidoValidado(BaseModel):
    """Pedido conferido contra o diretório: todos os campos existem."""

    tipo: Tipo
    pessoa: str
    email: str
    time: str | None = None
    cargo: str | None = None
    nivel: str | None = None
    gestor: Gestor | None = None

    def para_api(self) -> dict[str, str | None]:
        return {
            "tipo": self.tipo,
            "pessoa": self.pessoa,
            "time": self.time,
            "cargo": self.cargo,
            "nivel": self.nivel,
        }
