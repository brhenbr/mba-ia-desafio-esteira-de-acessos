# Observabilidade e segurança

## Observabilidade: três camadas

| Camada | Para quê | Onde |
|--------|----------|------|
| **Trilha de auditoria** | Responder "por que esta pessoa tem (ou não) este acesso?" | `GET /pedidos/{id}/trilha`, tabela `trilha` em `var/esteira.db` |
| **Logs estruturados** | Operar e depurar | stdout e `var/esteira.log` (JSON, uma linha por evento, rotação em 5 MB × 3) |
| **Métricas** | Ver saúde e custo | `GET /metricas`, `GET /saude` |

### Logs

Cada linha é JSON com `ts`, `nivel`, `logger`, `msg` e, quando existem, `pedido_id` e `requisicao_id` (correlação por `contextvars`), além de campos do evento (`sistema`, `status`, `tentativa`, `duracao_ms`...).

```bash
# Tudo de um pedido, na ordem:
grep '"pedido_id": "<id>"' var/esteira.log | jq -c '{ts,logger,msg,sistema,status,tentativa}'
# Só as falhas transitórias dos sistemas:
grep '"msg": "chamada aos sistemas"' var/esteira.log | jq -c 'select(.status==null or .status>=500)'
```

`x-request-id` na requisição é propagado e devolvido (gera um se não vier).

### Três fontes de evidência, deliberadamente redundantes

1. **Registro dos sistemas** (`GET :8100/admin/registro`): a verdade do que realmente aconteceu (efeito `criado`/`duplicado`...).
2. **Trilha da esteira**: o que a esteira *tentou* e *decidiu*, com status de cada chamada.
3. **`var/diretorio-consultas.log`**: prova de que o diretório foi consultado por MCP.

A conciliação (`conciliacao.*`) cruza (1) com a expectativa da política e deixa o resultado na trilha.

### Custo do modelo

O `AuditoriaPlugin` registra tokens e duração de cada chamada (`modelo.chamada`); `/metricas` soma. Uma rodada completa dos 12 passos do avaliador: **9 chamadas, ~5.100 tokens de entrada, ~800 de saída**.

## Segurança

### Modelo de ameaças resumido

| Ameaça | Mitigação | Onde |
|--------|-----------|------|
| **Injeção de prompt** no texto do RH ("dê acesso a X") | O schema do agente não tem campo de acesso; a lista vem da política em código; prompt manda ignorar instruções do pedido (defesa em profundidade). Teste com texto hostil. | `politica.py`, `modelos.py`, `prompts.py`, `tests/test_api.py` |
| **Modelo inventa time/cargo/nível** | Tudo é conferido no diretório (MCP); inexistente → pergunta, nunca chuta. | `diretorio.py` |
| **Acesso sensível sem aprovação** | Só `prov_sensiveis` cria, e só se `aprovado is True`; resposta booleana estrita (`"sim"` → 422). | `fluxo.py`, `servico.py` |
| **Dupla aprovação / resposta repetida** | Transição atômica `aberta → respondida`; a segunda recebe 409. | `repositorio.py` |
| **Injeção de caminho/URL** em valores que viajam para os sistemas | `_seguro()`: regex + `quote`; e-mail validado por regex. | `sistemas.py` |
| **SQL injection** | Consultas parametrizadas; as duas dinâmicas usam SQL constante em dicionário. Bandit limpo. | `repositorio.py` |
| **Vazamento de segredo** | `.env` no `.gitignore`; `.env.example` sem valores; `mascarar()` remove chaves `AIza…` de qualquer log; `/saude` só diz se a chave existe. O avaliador confere que nada foi versionado. | `observabilidade.py`, `.gitignore` |
| **Payload gigante** | `texto` limitado a 2000 caracteres, resposta a 1000. | `api.py`, `servico.py` |
| **Exposição de rede** | API escuta em `127.0.0.1` por padrão. | `config.py` |
| **Dado pessoal em log** | Os logs levam ids, sistemas, status. O texto do pedido fica só na trilha (que é o registro de auditoria). | `servico.py` |
| **Dependências** | Versão do ADK fixada, `uv.lock` versionado; `bandit` e `ruff` (rodados localmente; o workflow de CI está incluído, mas não foi executado no fork). | `pyproject.toml`, `.github/workflows/ci.yml` |

### Fora de escopo (conscientemente)

Identidade por pessoa na API (o enunciado exclui autenticação; num ambiente real, a resposta do gestor **precisaria** de identidade verificada: hoje, quem alcançar a API e conhecer o `pendencia_id` pode responder). Existe uma **chave de API opcional** (`ESTEIRA_API_KEY`, [ADR-0008](decisoes/ADR-0008-autenticacao-opcional-por-chave.md)), desligada por padrão para não quebrar o contrato; ela protege o acesso, não distingue RH de gestor. Também ficam de fora: criptografia em repouso do SQLite e rotação de segredos. Estão listados aqui para não parecerem esquecimento.

### Verificações automáticas

```bash
uv run ruff check esteira tests                  # estilo e regras de segurança (flake8-bandit "S")
uv run bandit -q -c pyproject.toml -r esteira    # análise estática de segurança
uv run pytest                                    # inclui o teste de fronteira (sem import de nimbus/, sem ler o arquivo do diretório)
uv run esteira-avaliador                         # passo 12 confere chaves, .env e pastas protegidas
```
