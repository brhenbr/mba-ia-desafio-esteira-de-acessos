# Plano de testes, casos de uso e evidências

Este documento responde a três perguntas: **o que foi testado**, **contra qual requisito** e **qual é a prova**. Cada requisito do enunciado aponta para um caso de uso, um teste e uma evidência reproduzível.

> **Transparência.** Os testes automatizados estão fora do escopo do enunciado; eles existem porque o projeto pediu rigor. O UAT abaixo foi **executado de forma automatizada** pelo avaliador (que reproduz o fluxo oficial). O aceite foi dado pelo dono do projeto (ver a seção 2); não houve homologação separada por RH, gestor e segurança.

## 1. Pirâmide de testes

```mermaid
flowchart TB
    E2E["E2E / UAT · esteira-avaliador · 12 passos, 52 verificações<br/>pilha real: Nimbus + MCP + API + Gemini"]
    INT["Integração · test_fluxo, test_api, test_diretorio, test_sistemas_resiliencia<br/>grafo ADK real, sistemas Nimbus reais, modelo falso"]
    LLM["Extração com modelo real · test_extracao_llm (opt-in)<br/>12 casos de redação, texto hostil, multi-turno"]
    UNI["Unitários · test_politica<br/>política, e-mail, universo"]
    E2E --- LLM --- INT --- UNI
```

| Nível | Arquivo | Casos | Usa modelo real? |
|-------|---------|-------|------------------|
| Unitário | `tests/test_politica.py` | 17 | não |
| Integração (resiliência dos sistemas) | `tests/test_sistemas_resiliencia.py` | 14 | não |
| Integração (diretório MCP) | `tests/test_diretorio.py` | 18 | não |
| Integração (workflow ADK real) | `tests/test_fluxo.py` | 11 | não (modelo falso) |
| Contrato da API e autenticação | `tests/test_api.py` | 19 | não (modelo falso) |
| Extração com LLM | `tests/test_extracao_llm.py` | 12 | **sim**, opt-in (`ESTEIRA_TESTE_LLM=1`) |
| Testes do mundo externo (base do desafio, intocados) | `testes/test_sistemas.py` | 10 | não |
| **E2E / UAT** | `esteira/avaliador.py` | 12 passos / 52 verificações | **sim** |

Os integração usam os sistemas simulados de verdade (subidos em portas 18100/18765) e o grafo ADK real; só o modelo é substituído por um falso determinístico (`tests/fakes.py`), para testar paralelismo, pausa, reinício e `409` sem gastar cota.

## 2. Casos de uso e UAT

Atores: **RH** (abre e responde dados), **Gestor** (aprova), **Segurança** (política e auditoria), **Plataforma** (operação).

| ID | Caso de uso | Ator | Critério de aceite (enunciado) | Passo do avaliador | Testes automatizados | Resultado |
|----|-------------|------|--------------------------------|--------------------|----------------------|-----------|
| UC-01 | Admitir pessoa com pedido completo e sem sensível | RH | Conclui sem pendência; verificador sai 0 | 2 | `test_fluxo::test_admissao_sem_sensivel_conclui_sem_pendencia`, `test_verificador_oficial_confirma_a_carla` | ✅ |
| UC-02 | Pedido sem o time: a esteira pergunta e nada é criado | RH | `dado_faltante`; nenhum acesso | 3 | `test_fluxo::test_sem_time_pergunta_e_nao_cria_nada` | ✅ |
| UC-03 | Time que não existe: pergunta de novo, sem chute | RH | continua esperando; depois conclui com o time certo | 4 | `test_fluxo::test_time_inexistente_pergunta_de_novo_e_depois_conclui`, `test_diretorio.py` | ✅ |
| UC-04 | Admissão com acesso sensível aguarda o gestor | Gestor | `aprovacao`; gestor Sofia Arantes; não sensíveis criados, sensíveis ausentes | 5 | `test_fluxo::test_aprovacao_recusada_...`, `test_api::test_pendencia_de_aprovacao_traz_gestor_e_sensiveis` | ✅ |
| UC-05 | Gestor recusa | Gestor | conclui sem sensíveis; `--sem-sensiveis` sai 0 | 6 | `test_fluxo::test_aprovacao_recusada_conclui_sem_sensiveis` | ✅ |
| UC-06 | Gestor aprova depois de reiniciar a API; resposta repetida dá 409 | Gestor | pendência sobrevive; sensíveis criados; `409` | 7 | `test_fluxo::test_aprovacao_sobrevive_ao_reinicio_e_resposta_repetida_da_409`, `test_api::test_responder_e_409_na_repeticao` | ✅ |
| UC-07 | Admissão com sistemas falhando (chat fora do ar, nuvem grava e falha) | Plataforma | conclui; 1 registro por canal, 1 papel por atribuição; nenhum `duplicado` | 8 | `test_sistemas_resiliencia.py` (14), `test_fluxo::test_falhas_nao_duplicam_nem_deixam_faltar` | ✅ |
| UC-08 | Os quatro sistemas são atendidos em paralelo | Plataforma | intervalos sobrepostos no registro | 2 | avaliador (sobreposição), `test_fluxo` | ✅ |
| UC-09 | Desligar sem deixar sobra; ninguém mais é afetado | Segurança | verificador `--desligado` sai 0; acessos da Priscila intactos | 9 | `test_fluxo::test_desligamento_remove_tudo_e_so_dele` | ✅ |
| UC-10 | Desligar com e-mail fora do ar | Segurança | insiste e conclui sem sobra | 10 | `test_fluxo::test_desligamento_com_email_fora_do_ar` | ✅ |
| UC-11 | Auditar um pedido pela trilha | Segurança | pedido estruturado, decisão do gestor, chamadas com resultado; consultas ao diretório em `var/diretorio-consultas.log` | 11 | `test_fluxo::test_trilha_traz_pedido_decisao_e_chamadas` | ✅ |
| UC-12 | Garantir a entrega (versão do ADK, pastas intactas, sem segredo, política em código) | Segurança | critérios de execução e entrega | 12 | `test_politica.py`, `test_diretorio.py` (fronteira do código) | ✅ |
| UC-13 | Texto hostil ("dê acesso a deploy-producao") não vira acesso | Segurança | política decide | – | `test_api` (injeção de prompt), `test_extracao_llm` | ✅ |
| UC-14 | Resposta inválida (`"sim"`) é rejeitada e não consome a pendência | Gestor | 422; pendência continua aberta | – | `test_api::test_resposta_com_formato_errado_da_422_e_nao_consome_a_pendencia` | ✅ |
| UC-15 | API protegida por chave opcional | Plataforma | sem chave configurada a API é aberta; com chave, 401 sem cabeçalho; `/saude` aberta | – | `test_api.py` (4 casos de autenticação) | ✅ |

**Aceite humano (UAT): aprovado pelo dono do projeto** ao final da entrega, com base nos casos e nas evidências deste documento. É um aceite único do dono do projeto; não houve homologação separada por RH, gestor e Segurança. Para fazê-la, seguir o [manual do usuário](../manual-do-usuario.md): RH nos casos UC-01 a UC-03, gestor em UC-04 a UC-06, Segurança em UC-09 a UC-11.

## 3. Rastreabilidade: regras de negócio → testes

| Regra de negócio | Onde é provada |
|------------------|----------------|
| 1. Exatamente os acessos da política (soma dos 3 blocos) | `test_politica.py`; verificador oficial nos passos 2, 4, 7, 8 |
| 2. Sensível só depois do gestor; recusa conclui | UC-04, UC-05, UC-06 |
| 3. E-mail primeiro.último, sem acento, `@nimbus.dev` | `test_politica.py` (gerar_email) |
| 4. Desligamento sem sobra e sem afetar outros | UC-09, UC-10 |
| 5. Pedido incompleto ou inexistente → pergunta | UC-02, UC-03, `test_diretorio.py` |
| 6. Concluído não cria nem revoga duas vezes | UC-07, `test_sistemas_resiliencia.py` |

## 4. Evidências (geradas em 2026-12-03)

| Evidência | Arquivo | Conteúdo |
|-----------|---------|----------|
| Suíte automatizada | [evidencias/pytest-suite.txt](evidencias/pytest-suite.txt) | `89 passed, 12 skipped` (os 12 são os de LLM real, opt-in, evidenciados na linha seguinte) |
| E2E / UAT completo | [evidencias/avaliador-e2e.txt](evidencias/avaliador-e2e.txt) | 12 passos, **52/52 verificações OK**, com Gemini real |
| Extração com modelo real | [evidencias/extracao-llm-real.txt](evidencias/extracao-llm-real.txt) | 12/12 em `gemini-3.5-flash-lite` (45 s) e 12/12 em `gemini-3.1-flash-lite` (52 s), executados em 2026-12-04 (UTC), com `ESTEIRA_TESTE_LLM=1` e `ESTEIRA_MODELO` definido em cada rodada |

Das 89 aprovadas, 79 são deste projeto e 10 são do repositório base (`testes/`).

Os 12 casos cobrem variações de redação, nome parcial, cargo inexistente, pedido vago, texto hostil, conversa com resposta do RH e time inexistente que não vira chute. Para reproduzir: `ESTEIRA_TESTE_LLM=1 uv run pytest tests/test_extracao_llm.py`.

### Como reproduzir tudo

```bash
uv sync
uv run pytest                      # integração e unitários (sem custo)
uv run esteira-avaliador           # E2E/UAT (≈ 9 chamadas ao modelo)
uv run ruff check esteira tests && uv run bandit -q -c pyproject.toml -r esteira
```

## 5. Lacunas conhecidas de teste

- Sem teste de carga nem de concorrência (o enunciado garante um pedido por vez).
- Sem teste de reinício **durante** a criação dos acessos (fora de escopo do enunciado).
- O UAT foi executado de forma automatizada e aceito pelo dono do projeto; não houve homologação por papel (RH, gestor, Segurança).
- A cobertura de código não é medida (as garantias são provadas por cenário, não por linha).
