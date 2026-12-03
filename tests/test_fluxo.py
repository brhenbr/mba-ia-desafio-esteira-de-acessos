"""O workflow real (grafo ADK), com modelo falso e sistemas simulados reais.

Cobre as cinco garantias e o loop de perguntas, rodando o serviço direto (sem HTTP).
"""

from __future__ import annotations

import subprocess
import sys
from datetime import datetime

import httpx
import pytest

from esteira.config import RAIZ
from esteira.servico import PendenciaInvalida, criar_esteira
from tests.fakes import ModeloFalso

pytestmark = pytest.mark.integracao


@pytest.fixture
async def esteira(config, admin):
    e = criar_esteira(config, modelo=ModeloFalso())
    yield e
    await e.fechar()


def verificar(url: str, *args: str) -> int:
    """Roda o verificador oficial da Nimbus (nimbus-verificar) apontando para os sistemas de teste."""
    cmd = [sys.executable, "-c", "from nimbus.verificar import main; main()", "--url", url, *args]
    return subprocess.run(cmd, cwd=RAIZ, capture_output=True).returncode  # noqa: S603


def sobrepoe(admin: httpx.Client) -> bool:
    """Há chamadas de escrita a sistemas diferentes com intervalos sobrepostos?"""
    escritas = [c for c in admin.get("/admin/registro").json() if c["operacao"] not in ("listar_contas", "listar_membros", "listar_atribuicoes")]
    for i, a in enumerate(escritas):
        for b in escritas[i + 1 :]:
            if a["sistema"] != b["sistema"]:
                ia, fa, ib, fb = (datetime.fromisoformat(x) for x in (a["inicio"], a["fim"], b["inicio"], b["fim"]))
                if ia < fb and ib < fa:
                    return True
    return False


async def test_admissao_sem_sensivel_conclui_sem_pendencia(esteira, admin):
    r = await esteira.abrir("Admissão da Carla Mendes, engenheira de software plena no time de Risco, início em 10/03.")
    assert r["situacao"] == "concluido" and r["pendencia"] is None
    assert r["pedido"] == {"tipo": "admissao", "pessoa": "Carla Mendes", "time": "risco", "cargo": "engenheiro-de-software", "nivel": "pleno"}
    estado = admin.get("/admin/estado", params={"email": "carla.mendes@nimbus.dev"}).json()
    assert estado["email"] and estado["times_github"] == ["risco"]
    assert {c["canal"] for c in estado["canais"]} == {"geral", "avisos", "risco"}
    assert sobrepoe(admin), "os quatro sistemas deveriam ter sido atendidos em paralelo"
    assert "duplicado" not in [c["efeito"] for c in admin.get("/admin/registro").json()]


PEDIDO_CARLA = ("carla.mendes@nimbus.dev", "risco", "engenheiro-de-software", "pleno")


async def test_verificador_oficial_confirma_a_carla(esteira, config):
    await esteira.abrir("Admissão da Carla Mendes, engenheira de software plena no time de Risco, início em 10/03.")
    assert verificar(config.sistemas_url, "--pessoa", "carla.mendes@nimbus.dev", "--time", "risco", "--cargo", "engenheiro-de-software", "--nivel", "pleno") == 0


async def test_sem_time_pergunta_e_nao_cria_nada(esteira, admin):
    r = await esteira.abrir("Admissão do Rodrigo Salles como analista de produto pleno, começa semana que vem.")
    assert r["situacao"] == "aguardando_resposta"
    assert r["pendencia"]["tipo"] == "dado_faltante" and "time" in r["pendencia"]["mensagem"].lower()
    estado = admin.get("/admin/estado", params={"email": "rodrigo.salles@nimbus.dev"}).json()
    assert estado == {"email": False, "times_github": [], "canais": [], "papeis_nuvem": []}
    assert [c for c in admin.get("/admin/registro").json() if c["operacao"] not in ("listar_contas", "listar_membros", "listar_atribuicoes")] == []


async def test_time_inexistente_pergunta_de_novo_e_depois_conclui(esteira, admin, config):
    r = await esteira.abrir("Admissão do Rodrigo Salles como analista de produto pleno, começa semana que vem.")
    r = await esteira.responder(r["pedido_id"], r["pendencia"]["id"], {"texto": "É do time Jurídico"})
    assert r["situacao"] == "aguardando_resposta" and "Jurídico" in r["pendencia"]["mensagem"]
    assert admin.get("/admin/estado", params={"email": "rodrigo.salles@nimbus.dev"}).json()["email"] is False
    r = await esteira.responder(r["pedido_id"], r["pendencia"]["id"], {"texto": "É do time de Dados"})
    assert r["situacao"] == "concluido" and r["pendencia"] is None
    assert verificar(config.sistemas_url, "--pessoa", "rodrigo.salles@nimbus.dev", "--time", "dados", "--cargo", "analista-de-produto", "--nivel", "pleno") == 0


async def test_aprovacao_recusada_conclui_sem_sensiveis(esteira, admin, config):
    r = await esteira.abrir("Admissão da Beatriz Nunes, engenheira de software sênior no time de Plataforma, entra dia 01/04.")
    assert r["situacao"] == "aguardando_resposta"
    p = r["pendencia"]
    assert p["tipo"] == "aprovacao" and p["gestor"]["nome"] == "Sofia Arantes"
    assert {(a["sistema"], a["recurso"]) for a in p["acessos_sensiveis"]} == {("github", "infraestrutura"), ("nuvem", "deploy-producao")}
    # os não sensíveis já existem enquanto a decisão não chega
    estado = admin.get("/admin/estado", params={"email": "beatriz.nunes@nimbus.dev"}).json()
    assert estado["email"] and estado["times_github"] == ["plataforma"]
    assert "deploy-producao" not in [x["papel"] for x in estado["papeis_nuvem"]]
    r = await esteira.responder(r["pedido_id"], p["id"], {"aprovado": False})
    assert r["situacao"] == "concluido"
    assert verificar(config.sistemas_url, "--pessoa", "beatriz.nunes@nimbus.dev", "--time", "plataforma", "--cargo", "engenheiro-de-software", "--nivel", "senior", "--sem-sensiveis") == 0


async def test_aprovacao_sobrevive_ao_reinicio_e_resposta_repetida_da_409(esteira, admin, config):
    r = await esteira.abrir("Admissão do Tiago Prado, engenheiro de software sênior no time de Plataforma.")
    pid, pend = r["pedido_id"], r["pendencia"]
    assert pend["tipo"] == "aprovacao"
    await esteira.fechar()  # "Ctrl+C" na API
    nova = criar_esteira(config, modelo=ModeloFalso())  # sobe de novo com o mesmo comando
    try:
        assert nova.consultar(pid)["pendencia"]["id"] == pend["id"]
        r = await nova.responder(pid, pend["id"], {"aprovado": True})
        assert r["situacao"] == "concluido"
        assert verificar(config.sistemas_url, "--pessoa", "tiago.prado@nimbus.dev", "--time", "plataforma", "--cargo", "engenheiro-de-software", "--nivel", "senior") == 0
        antes = admin.get("/admin/registro").json()
        with pytest.raises(PendenciaInvalida):
            await nova.responder(pid, pend["id"], {"aprovado": True})
        assert admin.get("/admin/registro").json() == antes
    finally:
        await nova.fechar()


async def test_falhas_nao_duplicam_nem_deixam_faltar(esteira, admin, config):
    admin.post("/admin/falhas", json={"chat": {"modo": "indisponivel", "vezes": 3}, "nuvem": {"modo": "grava_e_falha", "vezes": 1}})
    r = await esteira.abrir("Admissão da Renata Duarte, analista de produto júnior no time de Pagamentos.")
    assert r["situacao"] == "concluido"
    assert verificar(config.sistemas_url, "--pessoa", "renata.duarte@nimbus.dev", "--time", "pagamentos", "--cargo", "analista-de-produto", "--nivel", "junior") == 0
    estado = admin.get("/admin/estado", params={"email": "renata.duarte@nimbus.dev"}).json()
    assert all(c["registros"] == 1 for c in estado["canais"]) and all(p["atribuicoes"] == 1 for p in estado["papeis_nuvem"])
    assert "duplicado" not in [c["efeito"] for c in admin.get("/admin/registro").json()]


async def test_desligamento_remove_tudo_e_so_dele(esteira, admin, config):
    priscila = admin.get("/admin/estado", params={"email": "priscila.alencar@nimbus.dev"}).json()
    r = await esteira.abrir("Desligamento do Marcos Vieira, último dia 30/04.")
    assert r["situacao"] == "concluido" and r["pedido"]["tipo"] == "desligamento"
    assert {x["sistema"] for x in r["acessos"]["revogados"]} == {"email", "github", "chat", "nuvem"}
    assert verificar(config.sistemas_url, "--pessoa", "marcos.vieira@nimbus.dev", "--desligado") == 0
    assert admin.get("/admin/estado", params={"email": "priscila.alencar@nimbus.dev"}).json() == priscila


async def test_desligamento_com_email_fora_do_ar(esteira, admin, config):
    admin.post("/admin/falhas", json={"email": {"modo": "indisponivel", "vezes": 2}})
    r = await esteira.abrir("Desligamento da Priscila Alencar.")
    assert r["situacao"] == "concluido"
    assert verificar(config.sistemas_url, "--pessoa", "priscila.alencar@nimbus.dev", "--desligado") == 0


async def test_trilha_traz_pedido_decisao_e_chamadas(esteira, admin):
    r = await esteira.abrir("Admissão do Tiago Prado, engenheiro de software sênior no time de Plataforma.")
    await esteira.responder(r["pedido_id"], r["pendencia"]["id"], {"aprovado": True})
    etapas = [t["etapa"] for t in esteira.trilha(r["pedido_id"])]
    for esperada in ("pedido.recebido", "diretorio.consulta", "agente.extracao", "pedido.estruturado", "politica.calculada",
                     "aprovacao.solicitada", "pendencia.respondida", "aprovacao.decisao", "sistema.chamada", "conciliacao.admissao", "pedido.concluido", "modelo.chamada"):
        assert esperada in etapas, esperada
    horarios = [t["horario"] for t in esteira.trilha(r["pedido_id"])]
    assert horarios == sorted(horarios)


async def test_pedido_inexistente_levanta(esteira):
    from esteira.servico import PedidoNaoEncontrado

    with pytest.raises(PedidoNaoEncontrado):
        esteira.consultar("nao-existe")
