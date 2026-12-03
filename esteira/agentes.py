"""O agente extrator e o plugin que audita as chamadas ao modelo.

O extrator é um `LlmAgent` com `output_schema`: o ADK obriga o modelo a devolver
JSON no formato de `PedidoExtraido`. Ele não tem ferramentas: o catálogo do
diretório (obtido por MCP) entra na instrução, e a conferência final contra o
diretório é feita em código (`esteira/diretorio.py`).
"""

from __future__ import annotations

import time
from typing import Any

from google.adk.agents import LlmAgent
from google.adk.agents.readonly_context import ReadonlyContext
from google.adk.models.base_llm import BaseLlm
from google.adk.plugins.base_plugin import BasePlugin
from google.genai import types

from esteira.modelos import PedidoExtraido
from esteira.observabilidade import obter_logger
from esteira.prompts import montar_instrucao
from esteira.repositorio import Repositorio

log = obter_logger("agentes")


def _instrucao(ctx: ReadonlyContext) -> str:
    return montar_instrucao(ctx.state["catalogo"])


def criar_extrator(modelo: str | BaseLlm) -> LlmAgent:
    """Agente que lê o texto do RH e devolve um `PedidoExtraido`.

    `include_contents="none"`: cada extração é independente. A conversa inteira
    (pedido + perguntas + respostas) já vem consolidada na entrada do nó, então
    o histórico de sessão do ADK não deve ser reenviado (evita duplicar contexto
    e gastar tokens à toa quando o agente roda de novo depois de uma resposta do RH).
    """
    return LlmAgent(
        name="extrator",
        model=modelo,
        instruction=_instrucao,
        output_schema=PedidoExtraido,
        include_contents="none",
        generate_content_config=types.GenerateContentConfig(
            temperature=0,
            # Falhas transitórias do Gemini (429/503/timeout) não devem derrubar o pedido.
            http_options=types.HttpOptions(
                timeout=60_000,
                retry_options=types.HttpRetryOptions(attempts=4, initial_delay=1.0, max_delay=8.0, exp_base=2.0),
            ),
        ),
    )


class AuditoriaPlugin(BasePlugin):
    """Registra cada chamada ao modelo na trilha do pedido (modelo, tokens, duração).

    A saída do agente não chega ao plugin como saída de nó, então o *pedido
    estruturado* é gravado pelo nó `validar` (ver `esteira/fluxo.py`); este plugin
    cobre o que só ele enxerga: o custo e o resultado bruto das chamadas ao modelo.
    """

    def __init__(self, repositorio: Repositorio) -> None:
        super().__init__(name="auditoria")
        self._repo = repositorio
        self._inicios: dict[str, float] = {}

    async def before_model_callback(self, *, callback_context: Any, llm_request: Any) -> None:
        self._inicios[callback_context.session.id] = time.perf_counter()

    async def after_model_callback(self, *, callback_context: Any, llm_response: Any) -> None:
        pedido_id = callback_context.session.id
        inicio = self._inicios.pop(pedido_id, None)
        uso = llm_response.usage_metadata
        detalhe = {
            "agente": getattr(callback_context, "agent_name", "extrator"),
            "tokens_entrada": getattr(uso, "prompt_token_count", None) or 0,
            "tokens_saida": (getattr(uso, "candidates_token_count", None) or 0)
            + (getattr(uso, "thoughts_token_count", None) or 0),
            "duracao_ms": round((time.perf_counter() - inicio) * 1000) if inicio else None,
        }
        self._repo.registrar(pedido_id, "modelo.chamada", detalhe)
        log.info("chamada ao modelo", extra=detalhe)

    async def on_model_error_callback(self, *, callback_context: Any, llm_request: Any, error: Exception) -> None:
        self._repo.registrar(callback_context.session.id, "modelo.erro", {"erro": str(error)[:300]})
        log.error("erro na chamada ao modelo", extra={"erro": str(error)[:300]})
