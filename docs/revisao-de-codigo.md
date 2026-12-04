# Revisão de código e de desenho

Revisão feita após a entrega funcional (52/52 no avaliador), lendo `servico.py`, `fluxo.py`, `repositorio.py`, `politica.py`, `config.py` e `api.py`. Não é uma auditoria independente: quem revisou é quem escreveu. Por isso cada achado diz como verificar.

## 1. O que está bem desenhado

| Prática | Como aparece no projeto |
|---------|-------------------------|
| Separação em camadas | política pura (`politica.py`) → clientes dos sistemas (`sistemas.py`) → diretório (`diretorio.py`) → persistência (`repositorio.py`) → workflow (`fluxo.py`) → serviço (`servico.py`) → HTTP (`api.py`). Cada camada só conhece a de baixo. |
| Regra de negócio fora do modelo | O LLM só preenche `PedidoExtraido`; quem decide acesso é código determinístico (ADR-0007). |
| Idempotência por construção | Escrita sempre "verificar antes de gravar" e conferência final do estado real (ADR-0003). |
| Estado de negócio separado do estado do framework | `esteira.db` (negócio, trilha) × `sessoes.db` (ADK). O `409` não depende de comportamento do ADK (ADR-0004). |
| Testabilidade | `Dependencias` e `criar_app(config, esteira=...)` permitem injetar modelo falso; o grafo real é testado sem gastar cota. |
| Segurança básica | SQL parametrizado, `_seguro()` nos caminhos, segredos mascarados, limites de tamanho, bind em `127.0.0.1`. |
| Rastreabilidade das decisões | 8 ADRs, diário de bordo, documentos de arquitetura, política e testes. |
| Qualidade automatizada | `ruff` e `bandit` limpos, dependências travadas em `uv.lock`, workflow de CI incluído (não executado no fork). |

## 2. Achados

Gravidade: **M** média, **B** baixa. Nenhum afeta os critérios de aceite do enunciado.

| # | Gravidade | Achado | Impacto | Decisão |
|---|-----------|--------|---------|---------|
| R1 | B | `create_workflow` em `fluxo.py` é uma função de ~240 linhas com todos os nós como closures. Funciona e está documentada, mas os nós só são testáveis pelo grafo inteiro. | Manutenibilidade. | **Não refatorado agora**: mexer no grafo depois de validar 52/52 com o modelo real teria custo e risco maiores que o ganho. Candidato a próximo incremento: um módulo por grupo de nós (`nos_admissao.py`, `nos_desligamento.py`) com a mesma assinatura. |
| R2 | B | Situações do pedido (`"concluido"`, `"falhou"`, `"aguardando_resposta"`, `"processando"`) e etapas da trilha são strings soltas em vários arquivos. Um erro de digitação não é pego. | Manutenibilidade. | Candidato a `StrEnum`. Não alterado agora; o contrato da API exige as mesmas strings, e os testes de contrato as cobrem. |
| R3 | B | `Esteira._travas` (um `asyncio.Lock` por pedido) nunca é limpo. | Cresce com o número de pedidos, ~centenas de bytes cada. Irrelevante no escopo; vira vazamento num uso prolongado. | Documentado. |
| R4 | B | Entre `fechar_pendencia` (commit) e a retomada do workflow há uma janela. Se a API cair aí, a pendência fica fechada e o pedido em `processando`, sem retomar. | Fora do escopo do enunciado (só testa reinício **esperando** resposta humana), mas é o mesmo tipo de lacuna do reinício durante o provisionamento. | Documentado; a correção seria uma varredura de retomada na subida da API. |
| R5 | B | Se um nó `prov_*`/`rev_*` esgotar as tentativas internas (8) e o ADK o reexecutar, itens já removidos na rodada anterior aparecem como `ja_no_estado` e podem faltar em `acessos.revogados`. O **estado dos sistemas continua correto** (a conciliação final o confere); só o relatório de revogados fica incompleto. | Auditoria incompleta num caso raro (sistema fora do ar por mais de ~20 s). Dentro de uma mesma chamada, a recuperação após `504` é contada corretamente. | Documentado. A trilha (`sistema.chamada`) continua tendo todas as chamadas. |
| R6 | B | Sem paginação nem limite de taxa em `/metricas` e na trilha. | Irrelevante no volume do desafio. | Documentado. Com a chave de API ativa (ADR-0008), `/metricas` fica protegida. |
| R7 | B | Tipagem frouxa em pontos de fronteira (`Any` em `Dependencias.modelo`, contexto do ADK). Não há `mypy` no workflow de CI. | Erros de tipo só aparecem em teste. | Documentado. |
| R8 | B | O workflow de CI roda `ruff check`, mas não `ruff format --check`; `avaliador.py` tem linhas longas. | Estilo. | Documentado; `avaliador.py` é ferramenta, fora do bandit. |

## 3. Veredito

O desenho segue boas práticas para o tamanho do problema: camadas, separação entre o que é determinístico e o que não é, injeção de dependência para testes e decisões registradas. Os pontos fracos são de **manutenção** (R1, R2, R7), não de correção. Os achados que tocam comportamento (R4, R5) estão dentro do que o enunciado declara fora de escopo e estão listados, não escondidos.

Como verificar: `uv run ruff check esteira tests`, `uv run bandit -q -c pyproject.toml -r esteira` e a leitura dos trechos citados.
