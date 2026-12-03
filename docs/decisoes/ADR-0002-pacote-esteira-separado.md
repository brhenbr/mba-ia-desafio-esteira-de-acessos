# ADR-0002 · Solução em `esteira/`, testes em `tests/`

- **Estado:** aceita · 2026-12-03
- **Contexto:** `nimbus/`, `dados/` e `testes/` não podem ser alterados, e a solução não pode importar `nimbus/` (é o mundo externo).
- **Decisão:** a solução vive no pacote `esteira/`; os testes dela em `tests/` (o `testes/` do desafio continua intocado e é incluído no `pytest`). Nos testes de integração, `nimbus/` sobe como **subprocesso** em portas alternativas (18100/18765), nunca por `import` na solução.
- **Consequências:** a fronteira "mundo externo vs. solução" é verificável com um `grep`. O `pyproject.toml` lista os dois módulos em `module-name`.
