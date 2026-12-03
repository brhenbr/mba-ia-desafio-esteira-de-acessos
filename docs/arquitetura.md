# Arquitetura em diagramas

Complementa a seção [Arquitetura do README](../README.md#arquitetura). Os diagramas são Mermaid: o GitHub e o VS Code (com extensão) os renderizam.

## 1. Camadas e responsabilidades

```mermaid
flowchart TB
    subgraph Externo["Mundo externo (nimbus/, não importado)"]
        SIS[Sistemas simulados :8100]
        MCP[Diretório MCP :8765]
    end
    subgraph Esteira["Solução (esteira/)"]
        API["api.py<br/>contrato HTTP, correlação, 404/409/422"]
        SVC["servico.py<br/>Runner, 409 atômico, situação"]
        FLX["fluxo.py<br/>grafo ADK"]
        AGT["agentes.py<br/>LlmAgent + plugin de auditoria"]
        POL["politica.py<br/>ÚNICA fonte da lista de acessos"]
        DIR["diretorio.py<br/>cliente MCP + validação"]
        CLI["sistemas.py<br/>verificar-antes-de-escrever"]
        REP["repositorio.py<br/>pedidos, pendências, trilha"]
        OBS["observabilidade.py<br/>logs JSON + correlação"]
    end
    API --> SVC --> FLX
    FLX --> AGT & POL & DIR & CLI
    DIR --> MCP
    CLI --> SIS
    FLX --> REP
    SVC --> REP
    AGT --> REP
    API -.-> OBS
```

**Regra de dependência:** `politica.py` não depende de nada (nem do modelo, nem de rede); `fluxo.py` orquestra; `sistemas.py` e `diretorio.py` são as únicas portas para fora.

## 2. Ciclo de vida de um pedido

```mermaid
stateDiagram-v2
    [*] --> processando: POST /pedidos
    processando --> aguardando_resposta: dado faltante ou aprovação pendente
    aguardando_resposta --> processando: POST /respostas (200)
    processando --> concluido: reconciliação OK
    processando --> falhou: erro não recuperável
    concluido --> [*]
    falhou --> [*]
```

A API só devolve quando o pedido está em `aguardando_resposta`, `concluido` ou `falhou`.

## 3. Admissão com aprovação, reinício e `409` (passos 5 a 7 do avaliador)

```mermaid
sequenceDiagram
    autonumber
    actor RH
    actor Gestor as Gestora (Sofia)
    participant API
    participant WF as Workflow ADK
    participant DB as SQLite
    participant SIS as Sistemas Nimbus

    RH->>API: POST /pedidos "Admissão do Tiago... Plataforma"
    API->>WF: run_async(texto)
    WF->>WF: extrator → validar (MCP) → planejar (política)
    par 4 ramos em paralelo
        WF->>SIS: e-mail / GitHub / chat / nuvem (não sensíveis)
    and ramo de aprovação
        WF->>DB: abre pendência "aprovacao" (gestor: Sofia)
        Note over WF: RequestInput pausa só este ramo
    end
    API-->>RH: 201 aguardando_resposta + pendência (gestor, sensíveis)

    Note over API,DB: ⚡ API reiniciada (Ctrl+C e sobe de novo)

    RH->>API: GET /pedidos/{id}
    API->>DB: lê pendência aberta
    API-->>RH: ainda aguardando_resposta
    Gestor->>API: POST /respostas {aprovado: true}
    API->>DB: UPDATE ... WHERE aberta=1 (atômico)
    API->>WF: retoma (function_response)
    WF->>SIS: github:infraestrutura + nuvem:deploy-producao
    WF->>SIS: reconcilia (só leituras)
    API-->>Gestor: 200 concluido
    Gestor->>API: POST /respostas (de novo)
    API->>DB: UPDATE ... WHERE aberta=1 → 0 linhas
    API-->>Gestor: 409 (nada muda, nada é chamado)
```

## 4. Por que a nuvem não duplica: a escrita que "grava e falha"

```mermaid
sequenceDiagram
    participant C as ClienteSistemas
    participant N as Nuvem (sem chave de idempotência)
    Note over C,N: tentativa 1
    C->>N: GET /nuvem/papeis?email=… (verificar)
    N-->>C: [] (papel ainda não existe)
    C->>N: POST /nuvem/papeis
    Note over N: ⚠ aplica o efeito…
    N-->>C: 504 (a resposta se perdeu)
    Note over C: não sei se gravou → NÃO reenvia às cegas
    Note over C,N: tentativa 2 (após backoff)
    C->>N: GET /nuvem/papeis?email=… (reverificar)
    N-->>C: [{papel: leitura-basica}] ✅ já existe
    Note over C: sucesso, sem nova escrita
```

No registro dos sistemas isso aparece como **uma** chamada `atribuir_papel` (status 504, efeito `criado`), jamais `duplicado`.

## 5. O que é determinístico e o que não é

| Determinístico (código) | Não determinístico (modelo) |
|-------------------------|------------------------------|
| Conferência no diretório | **Leitura do texto** em `PedidoExtraido` |
| Política: lista de acessos, sensíveis | |
| Aprovação, retomada, `409` | |
| Escrita idempotente, retentativa | |
| Reconciliação e conclusão | |
| Trilha e métricas | |

O modelo é a única fonte de não determinismo, e sua saída é **dado a ser conferido**, nunca decisão.
