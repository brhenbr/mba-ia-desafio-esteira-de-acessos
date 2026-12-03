# ADR-0005 · Escolha dos modelos Gemini (medida, não suposta)

- **Estado:** aceita · 2026-12-03
- **Contexto:** o enunciado alerta: "meça a latência", "desconfie dos modelos menores", "um modelo para desenvolver e outro para validar". Conta com plano pago, mas a orientação é gastar pouco.
- **Medição** (8 pedidos + 1 conversa multi-turno, `temperature=0`, mesmo prompt e schema do agente; script no diário):

| Modelo | Acertos | Latência/chamada | Tokens de saída (9 chamadas) |
|--------|---------|------------------|------------------------------|
| `gemini-2.5-flash`, `gemini-2.5-flash-lite` | n/a | n/a | **404: indisponíveis para contas novas** |
| `gemini-3.5-flash-lite` | 9/9 | **0,9 s** | **727** |
| `gemini-3.1-flash-lite` | 9/9 | 1,5 s | 794 |
| `gemini-3.5-flash` | 9/9 | 3,4 s | 4.412 |
| `gemini-3.6-flash` | 9/9 | 3,5 s | 4.268 |

- **Decisão:** desenvolvimento com `gemini-3.5-flash-lite` (o mais rápido e barato); validação com `gemini-3.1-flash-lite` (acerto igual, **cota separada**). Configurável por `ESTEIRA_MODELO`.
- **Por quê:** a tarefa é extração para um schema curto, em que os modelos "flash" cheios gastam ~6× mais tokens de saída (raciocínio interno) sem acertar mais. O mundo real do desafio não exige raciocínio profundo: a decisão difícil (acesso) está no código.
- **Consequências:** o padrão do `.env.example` que eu tinha posto inicialmente (`gemini-2.5-flash`) estava errado e foi corrigido. Se a extração falhar com modelos lite, subir para `gemini-3.5-flash` é só mudar a variável.
