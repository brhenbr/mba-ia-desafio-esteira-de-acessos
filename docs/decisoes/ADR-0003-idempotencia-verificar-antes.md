# ADR-0003 · Idempotência por "verificar antes de escrever"

- **Estado:** aceita · 2026-12-03
- **Contexto:** `503` não aplica efeito; `504` (`grava_e_falha`) aplica e perde a resposta. A nuvem não tem chave de idempotência e duplica a cada `POST`. O chat duplica sem a chave. Criar o repetido e limpar depois **não vale**.
- **Decisão:** toda tentativa começa consultando o estado real do sistema (leituras nunca falham) e só escreve se o recurso ainda não está lá. Depois de qualquer falha, o laço volta e **reverifica**, absorvendo o `504` com efeito. Chat ainda envia `Idempotency-Key` determinística; e-mail trata `409` como sucesso.
- **Alternativas:**
  - `RetryConfig` do ADK no nó: repete a escrita às cegas → duplicaria na nuvem. Fica como rede de segurança *externa*, nunca como mecanismo de idempotência.
  - Chave de idempotência própria + tabela de intenções: não resolve a nuvem, que não aceita chave.
  - Escrever e depois reconciliar apagando duplicatas: proibido pelo enunciado.
- **Consequências:** custo de uma leitura extra por escrita (as leituras não têm a espera de 800 ms). Em troca, o registro dos sistemas fica limpo: sem `duplicado`.
- **Onde está:** `esteira/sistemas.py::_convergir`. Testes: `tests/test_sistemas_resiliencia.py`.
