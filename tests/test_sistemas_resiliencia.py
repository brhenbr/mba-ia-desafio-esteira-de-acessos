"""Garantia 3: cada acesso acontece uma vez só, mesmo com os sistemas falhando.

Roda contra os sistemas simulados reais (subprocesso) com falhas injetadas.
O critério central é o mesmo do avaliador: nenhuma chamada no registro dos
sistemas pode ter efeito `duplicado`.
"""

from __future__ import annotations

import httpx
import pytest

from esteira.sistemas import ClienteSistemas, ErroSistema

pytestmark = pytest.mark.integracao

EMAIL = "renata.duarte@nimbus.dev"
PID = "pedido-teste"


def registro(admin: httpx.Client) -> list[dict]:
    return admin.get("/admin/registro").json()


def efeitos(admin: httpx.Client) -> list[str]:
    return [c["efeito"] for c in registro(admin)]


def falhas(admin: httpx.Client, corpo: dict) -> None:
    assert admin.post("/admin/falhas", json=corpo).status_code == 200


@pytest.fixture
async def cliente(config, repo, admin):
    c = ClienteSistemas(config, repo)
    yield c
    await c.fechar()


async def test_caminho_feliz_cria_uma_vez_cada(cliente, admin):
    assert await cliente.garantir_email(PID, EMAIL) == "aplicado"
    await cliente.garantir_github(PID, "pagamentos", EMAIL)
    await cliente.garantir_chat(PID, "geral", EMAIL)
    await cliente.garantir_papel(PID, EMAIL, "leitura-basica")
    estado = admin.get("/admin/estado", params={"email": EMAIL}).json()
    assert estado["email"] is True
    assert estado["times_github"] == ["pagamentos"]
    assert estado["canais"] == [{"canal": "geral", "registros": 1}]
    assert estado["papeis_nuvem"] == [{"papel": "leitura-basica", "atribuicoes": 1}]
    assert "duplicado" not in efeitos(admin)


async def test_garantir_duas_vezes_nao_escreve_de_novo(cliente, admin):
    await cliente.garantir_papel(PID, EMAIL, "leitura-basica")
    assert await cliente.garantir_papel(PID, EMAIL, "leitura-basica") == "ja_no_estado"
    await cliente.garantir_chat(PID, "geral", EMAIL)
    assert await cliente.garantir_chat(PID, "geral", EMAIL) == "ja_no_estado"
    escritas = [c for c in registro(admin) if c["operacao"] in ("atribuir_papel", "adicionar_membro")]
    assert len(escritas) == 2
    assert "duplicado" not in efeitos(admin)


async def test_nuvem_grava_e_falha_nao_duplica(cliente, admin):
    """O caso crítico: a nuvem aplica o efeito e responde 504; sem chave de idempotência."""
    falhas(admin, {"nuvem": {"modo": "grava_e_falha", "vezes": 1}})
    await cliente.garantir_papel(PID, EMAIL, "leitura-basica")
    estado = admin.get("/admin/estado", params={"email": EMAIL}).json()
    assert estado["papeis_nuvem"] == [{"papel": "leitura-basica", "atribuicoes": 1}]
    escritas = [c for c in registro(admin) if c["operacao"] == "atribuir_papel"]
    assert [c["status"] for c in escritas] == [504]  # uma só escrita; a retentativa só verificou
    assert "duplicado" not in efeitos(admin)


async def test_chat_indisponivel_depois_conclui(cliente, admin):
    falhas(admin, {"chat": {"modo": "indisponivel", "vezes": 3}})
    await cliente.garantir_chat(PID, "geral", EMAIL)
    estado = admin.get("/admin/estado", params={"email": EMAIL}).json()
    assert estado["canais"] == [{"canal": "geral", "registros": 1}]
    assert efeitos(admin).count("criado") == 1
    assert "duplicado" not in efeitos(admin)


async def test_chat_grava_e_falha_nao_duplica(cliente, admin):
    falhas(admin, {"chat": {"modo": "grava_e_falha", "vezes": 2}})
    await cliente.garantir_chat(PID, "geral", EMAIL)
    estado = admin.get("/admin/estado", params={"email": EMAIL}).json()
    assert estado["canais"] == [{"canal": "geral", "registros": 1}]
    assert "duplicado" not in efeitos(admin)


async def test_email_grava_e_falha_converge(cliente, admin):
    falhas(admin, {"email": {"modo": "grava_e_falha", "vezes": 1}})
    await cliente.garantir_email(PID, EMAIL)
    assert admin.get("/admin/estado", params={"email": EMAIL}).json()["email"] is True


async def test_github_indisponivel_converge(cliente, admin):
    falhas(admin, {"github": {"modo": "indisponivel", "vezes": 2}})
    await cliente.garantir_github(PID, "risco", EMAIL)
    assert admin.get("/admin/estado", params={"email": EMAIL}).json()["times_github"] == ["risco"]


async def test_falha_permanente_levanta_erro_sem_duplicar(cliente, admin):
    falhas(admin, {"nuvem": {"modo": "indisponivel", "vezes": 999}})
    with pytest.raises(ErroSistema):
        await cliente.garantir_papel(PID, EMAIL, "leitura-basica")
    assert admin.get("/admin/estado", params={"email": EMAIL}).json()["papeis_nuvem"] == []


async def test_modo_lento_so_demora(cliente, admin):
    falhas(admin, {"email": {"modo": "lento", "vezes": 1, "ms": 100}})
    await cliente.garantir_email(PID, EMAIL)
    assert admin.get("/admin/estado", params={"email": EMAIL}).json()["email"] is True


async def test_revogacao_remove_tudo_da_pessoa_e_so_dela(cliente, admin):
    marcos, priscila = "marcos.vieira@nimbus.dev", "priscila.alencar@nimbus.dev"
    antes_priscila = admin.get("/admin/estado", params={"email": priscila}).json()
    await cliente.remover_email(PID, marcos)
    for time_ in ("pagamentos", "infraestrutura", "plataforma"):
        await cliente.remover_github(PID, time_, marcos)
    for canal in ("geral", "avisos", "pagamentos"):
        await cliente.remover_chat(PID, canal, marcos)
    papeis = await cliente.remover_papeis(PID, marcos)
    assert "deploy-producao" in papeis
    depois = admin.get("/admin/estado", params={"email": marcos}).json()
    assert depois == {"email": False, "times_github": [], "canais": [], "papeis_nuvem": []}
    assert admin.get("/admin/estado", params={"email": priscila}).json() == antes_priscila


async def test_revogacao_com_email_fora_do_ar(cliente, admin):
    falhas(admin, {"email": {"modo": "indisponivel", "vezes": 2}})
    await cliente.remover_email(PID, "priscila.alencar@nimbus.dev")
    assert admin.get("/admin/estado", params={"email": "priscila.alencar@nimbus.dev"}).json()["email"] is False


async def test_revogacao_com_nuvem_grava_e_falha(cliente, admin):
    falhas(admin, {"nuvem": {"modo": "grava_e_falha", "vezes": 2}})
    await cliente.remover_papeis(PID, "marcos.vieira@nimbus.dev")
    assert admin.get("/admin/estado", params={"email": "marcos.vieira@nimbus.dev"}).json()["papeis_nuvem"] == []


async def test_toda_chamada_deixa_rastro_na_trilha(cliente, repo, admin):
    falhas(admin, {"nuvem": {"modo": "indisponivel", "vezes": 1}})
    repo.criar_pedido(PID, "texto")
    await cliente.garantir_papel(PID, EMAIL, "leitura-basica")
    chamadas = [t["detalhe"] for t in repo.trilha(PID) if t["etapa"] == "sistema.chamada"]
    escritas = [c for c in chamadas if c["operacao"] == "atribuir_papel"]
    assert [c["status"] for c in escritas] == [503, 201]
    assert [c["resultado"] for c in escritas] == ["erro_transitorio", "ok"]
    assert escritas[1]["tentativa"] == 2


def test_valores_perigosos_nao_chegam_a_url():
    from esteira.sistemas import _seguro

    for ruim in ("../admin/reset", "a/b", "x y", "a?b=1", ""):
        with pytest.raises(ValueError):
            _seguro(ruim)
