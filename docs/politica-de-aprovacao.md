# Política de aprovação de acessos sensíveis

Este documento registra **quem decide o quê** na esteira. O enunciado define duas fontes de decisão: a **política de acessos** (`dados/politica.json`), que diz o que cada pessoa recebe e o que é sensível, e o **gestor do time**, que decide sobre o sensível. Nada aqui é configurável pelo modelo de linguagem.

## 1. Regras (o que o enunciado manda e onde está no código)

| # | Regra | Fonte | Implementação |
|---|-------|-------|---------------|
| R1 | Os acessos da pessoa são a soma de `todos` + bloco do time + bloco do nível. | `dados/politica.json` | `Politica.acessos` em [esteira/politica.py](../esteira/politica.py) |
| R2 | Um acesso é **sensível** se estiver no bloco `sensiveis` (hoje: GitHub `infraestrutura`, nuvem `deploy-producao`). | `dados/politica.json` | `Politica.__init__` (`_sensiveis`) |
| R3 | Acesso sensível só é criado **depois** que o gestor **do time** da pessoa aprova. | enunciado, regra 2 | nó `prov_sensiveis` em [esteira/fluxo.py](../esteira/fluxo.py) só cria se `aprovado is True` |
| R4 | O gestor é o do time, lido do diretório pelo MCP (não vem do pedido nem do modelo). | `dados/diretorio.json` via MCP | `Diretorio.validar` → `PedidoValidado.gestor` |
| R5 | A pendência de aprovação **identifica o gestor** e lista os acessos sensíveis. | contrato da API | `Esteira._pendencia_para_api` (`gestor`, `acessos_sensiveis`) |
| R6 | Enquanto espera, a admissão **não para**: os não sensíveis são criados. | enunciado, Garantia 2 | `aprovacao` pausa só o próprio ramo (`RequestInput`); os ramos `prov_*` seguem |
| R7 | **Aprovado** → sensíveis são criados. **Recusado** → o pedido conclui, sem erro, sem os sensíveis. | regra 2 | `aprovacao` → `prov_sensiveis` → `concluir_admissao` |
| R8 | A resposta é estritamente `{"aprovado": true}` ou `{"aprovado": false}`. Qualquer outra coisa (ex.: `"sim"`) é rejeitada com 422 e a pendência continua aberta. | contrato | `Esteira._validar_resposta` |
| R9 | Responder **de novo** a mesma pendência (ou um id que não existe) dá **409** e não muda nada. | contrato | `Repositorio.fechar_pendencia` (`UPDATE ... WHERE aberta = 1`) |
| R10 | A pendência **sobrevive a reinício** da API e, ao aprovar depois, os sensíveis são criados. | Garantia 2 | pendência e sessão do ADK em SQLite |
| R11 | Se o time não tem acesso sensível, **não há pendência** de aprovação. | Garantia 2 | `aprovacao` devolve `necessario: False` |
| R12 | Toda decisão fica na trilha com o gestor e o resultado. | trilha de auditoria | etapas `aprovacao.solicitada`, `pendencia.respondida`, `aprovacao.decisao` |

## 2. Fluxo da decisão

```mermaid
sequenceDiagram
    autonumber
    participant RH
    participant API as API da esteira
    participant WF as Workflow (ADK)
    participant G as Gestor do time
    RH->>API: POST /pedidos (admissão)
    API->>WF: executa
    par ramos paralelos
        WF->>WF: cria e-mail, GitHub, chat, nuvem (não sensíveis)
    and ramo da aprovação
        WF-->>API: RequestInput "aprovacao" (pausa só este ramo)
    end
    API-->>RH: 201 aguardando_resposta, tipo aprovacao, gestor e acessos sensíveis
    G->>API: POST /pedidos/{id}/respostas {"aprovado": true|false}
    API->>API: fecha a pendência de forma atômica (senão 409)
    API->>WF: retoma com function_response
    alt aprovado
        WF->>WF: cria os sensíveis
    else recusado
        WF->>WF: registra sensiveis.recusados, não cria nada
    end
    WF->>WF: confere o estado real dos 4 sistemas
    API-->>G: 200 concluido
```

## 3. Matriz de resultado

| Situação | Pendência | Sensíveis | Não sensíveis | Situação final |
|----------|-----------|-----------|---------------|----------------|
| Perfil sem sensível | nenhuma | n/a | criados | `concluido` |
| Perfil com sensível, aguardando | `aprovacao` (gestor + acessos) | **ausentes** | **criados** | `aguardando_resposta` |
| Aprovado | nenhuma | criados | criados | `concluido` |
| Recusado | nenhuma | ausentes | criados | `concluido` (sem erro) |
| Resposta inválida (`"sim"`) | continua aberta | ausentes | criados | `aguardando_resposta` (422) |
| Resposta repetida | n/a | inalterado | inalterado | inalterado (409) |

## 4. O que esta política **não** cobre (decisões conscientes)

- **Quem é o respondente não é verificado.** O enunciado coloca autenticação fora de escopo: "a resposta do gestor chega pela mesma rota". Qualquer cliente que conheça o `pendencia_id` consegue responder. Existe uma chave de API opcional (ver [ADR-0008](decisoes/ADR-0008-autenticacao-opcional-por-chave.md)), mas ela protege o acesso à API, não prova que quem respondeu é o gestor.
- **Sem delegação nem prazo (SLA).** Se o gestor não responder, o pedido fica aguardando indefinidamente.
- **O desligamento não pede aprovação**: revogar não é sensível; a regra do enunciado vale só para conceder.

## 5. Como esta política é testada

| Regra | Teste |
|-------|-------|
| R1, R2 | `tests/test_politica.py` |
| R3, R6, R7 | `test_fluxo.py::test_aprovacao_recusada_conclui_sem_sensiveis`, avaliador passos 5 e 6 |
| R4, R5 | `test_api.py::test_pendencia_de_aprovacao_traz_gestor_e_sensiveis`, avaliador passo 5 |
| R8 | `test_api.py::test_resposta_com_formato_errado_da_422_e_nao_consome_a_pendencia` |
| R9, R10 | `test_fluxo.py::test_aprovacao_sobrevive_ao_reinicio_e_resposta_repetida_da_409`, avaliador passo 7 |
| R12 | `test_fluxo.py::test_trilha_traz_pedido_decisao_e_chamadas`, avaliador passo 11 |

Registro completo em [testes/plano-e-evidencias.md](testes/plano-e-evidencias.md).
