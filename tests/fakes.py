"""Modelo de linguagem falso e determinístico para testar o workflow real sem gastar cota.

Imita o extrator: lê a conversa e devolve `PedidoExtraido` em JSON por regras simples.
Serve para exercitar o grafo (paralelismo, pausas, falhas); a qualidade da extração
de verdade é coberta pelos testes marcados com `llm`.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import AsyncGenerator

from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_response import LlmResponse
from google.genai import types

TIMES = {"pagamentos", "risco", "plataforma", "dados"}
CARGOS = {
    "engenheir[ao] de software": "engenheiro-de-software",
    "engenheir[ao] de dados": "engenheiro-de-dados",
    "analista de produto": "analista-de-produto",
}


def _sem_acento(t: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", t) if not unicodedata.combining(c))


def extrair_regras(conversa: str) -> dict:
    texto = _sem_acento(conversa)
    original = _sem_acento(conversa.split("PERGUNTA DO SISTEMA")[0])
    tipo = "desligamento" if re.search(r"desligamento", original, re.I) else ("admissao" if re.search(r"admiss", original, re.I) else None)
    m = re.search(r"(?:Admissao|Desligamento) d[ao] ([A-Z][a-z]+(?: [A-Z][a-z]+)+)", original)
    pessoa = m.group(1) if m else None
    times = re.findall(r"time (?:de |do |da )?([\wÀ-ÿ]+)", conversa, re.I)
    time_citado = times[-1] if times else None
    cargo = next((v for k, v in CARGOS.items() if re.search(k, texto, re.I)), None)
    cargo_citado = None if cargo else (re.search(r"(astronauta)", texto, re.I) or [None, None])[1]
    nivel_m = re.search(r"\b(junior|plen[ao]|senior)\b", texto, re.I)
    nivel = None
    if nivel_m:
        nivel = {"juni": "junior", "plen": "pleno", "seni": "senior"}[nivel_m.group(1).lower()[:4]]
    return {
        "tipo": tipo,
        "pessoa": pessoa,
        "time": _sem_acento(time_citado).lower() if time_citado and _sem_acento(time_citado).lower() in TIMES else None,
        "time_citado": time_citado,
        "cargo": cargo,
        "cargo_citado": cargo_citado,
        "nivel": nivel,
        "nivel_citado": nivel,
    }


class ModeloFalso(BaseLlm):
    model: str = "modelo-falso"
    chamadas: list[str] = []

    async def generate_content_async(self, llm_request, stream: bool = False) -> AsyncGenerator[LlmResponse, None]:
        conversa = "\n".join(p.text or "" for c in llm_request.contents for p in c.parts)
        self.chamadas.append(conversa)
        yield LlmResponse(
            content=types.Content(role="model", parts=[types.Part(text=json.dumps(extrair_regras(conversa)))]),
            usage_metadata=types.GenerateContentResponseUsageMetadata(prompt_token_count=100, candidates_token_count=20),
        )
