# ADR-0001 · Versão do Google ADK

- **Estado:** aceita · 2026-12-03
- **Contexto:** o enunciado pede ADK série 2, ≥ 2.2.0 (a do curso), com versão exata fixada. O `uv` resolveu a mais nova: 2.15.1.
- **Decisão:** fixar `google-adk==2.15.1` (e o `uv.lock` versionado).
- **Alternativas:** 2.2.0 (a do curso). Descartada: a API de workflow (`JoinNode`, `RetryConfig`, `RequestInput`, ciclos) foi validada na 2.15.1 por spike, e o enunciado aceita "ou mais nova".
- **Consequências:** exemplos do curso podem divergir em detalhes. Qualquer upgrade exige rodar a suíte inteira, pois a retomada de sessão depende de comportamento interno do ADK.
