"""Garantia 1: a política decide, em código, e o resultado é exatamente a soma dos três blocos."""

import pytest

from esteira.config import carregar_config
from esteira.politica import Acesso, Politica, gerar_email


@pytest.fixture(scope="module")
def politica() -> Politica:
    return Politica.carregar(carregar_config().politica_caminho)


def recursos(acessos: list[Acesso], sistema: str) -> list[str]:
    return [a.recurso for a in acessos if a.sistema == sistema]


def test_carla_risco_pleno(politica):
    acessos = politica.acessos("risco", "pleno")
    assert any(a.sistema == "email" for a in acessos)
    assert recursos(acessos, "github") == ["risco"]
    assert recursos(acessos, "chat") == ["geral", "avisos", "risco"]
    assert recursos(acessos, "nuvem") == ["leitura-basica", "risco-leitura", "deploy-homolog"]
    assert not any(a.sensivel for a in acessos)


def test_plataforma_senior_tem_dois_sensiveis(politica):
    acessos = politica.acessos("plataforma", "senior")
    sensiveis = {(a.sistema, a.recurso) for a in acessos if a.sensivel}
    assert sensiveis == {("github", "infraestrutura"), ("nuvem", "deploy-producao")}
    assert recursos(acessos, "github") == ["plataforma", "infraestrutura"]


def test_dados_senior_so_tem_sensivel_de_nuvem(politica):
    sensiveis = {(a.sistema, a.recurso) for a in politica.acessos("dados", "senior") if a.sensivel}
    assert sensiveis == {("nuvem", "deploy-producao")}


def test_junior_nao_recebe_deploy(politica):
    assert recursos(politica.acessos("pagamentos", "junior"), "nuvem") == ["leitura-basica", "pagamentos-leitura"]


def test_sem_duplicatas(politica):
    for time in politica.times_conhecidos():
        for nivel in politica.niveis_conhecidos():
            acessos = politica.acessos(time, nivel)
            assert len(acessos) == len(set(acessos))


def test_time_ou_nivel_desconhecido_levanta(politica):
    with pytest.raises(KeyError):
        politica.acessos("juridico", "pleno")
    with pytest.raises(KeyError):
        politica.acessos("risco", "estagiario")


def test_universo_cobre_tudo_que_a_politica_pode_conceder(politica):
    u = politica.universo()
    assert set(u["github"]) == {"pagamentos", "risco", "plataforma", "infraestrutura", "dados"}
    assert "deploy-producao" in u["nuvem"] and "geral" in u["chat"]
    for time in politica.times_conhecidos():
        for nivel in politica.niveis_conhecidos():
            for a in politica.acessos(time, nivel):
                if a.sistema != "email":
                    assert a.recurso in u[a.sistema]


@pytest.mark.parametrize(
    ("nome", "esperado"),
    [
        ("Carla Mendes", "carla.mendes@nimbus.dev"),
        ("Rodrigo Salles", "rodrigo.salles@nimbus.dev"),
        ("Tiago Prado", "tiago.prado@nimbus.dev"),
        ("  José   Antônio  da Çosta ", "jose.costa@nimbus.dev"),
        ("Ana Maria de Souza Pereira", "ana.pereira@nimbus.dev"),
        ("Joana D'Arc", "joana.darc@nimbus.dev"),
    ],
)
def test_gerar_email(nome, esperado):
    assert gerar_email(nome) == esperado


@pytest.mark.parametrize("nome", ["", "Carla", "   ", "../ ../"])
def test_gerar_email_rejeita_nome_invalido(nome):
    with pytest.raises(ValueError):
        gerar_email(nome)
