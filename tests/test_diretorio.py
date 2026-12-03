"""Conferência do pedido extraído contra o diretório, sempre via MCP."""

from __future__ import annotations

from pathlib import Path

import pytest

from esteira.config import RAIZ
from esteira.diretorio import Diretorio, ErroDiretorio
from esteira.modelos import PedidoExtraido

pytestmark = pytest.mark.integracao
PID = "pedido-dir"


@pytest.fixture
async def diretorio(config, repo):
    d = Diretorio(config.diretorio_mcp_url, repo)
    yield d
    await d.fechar()


@pytest.fixture
async def catalogo(diretorio):
    return await diretorio.catalogo(PID)


async def test_catalogo_traz_times_cargos_niveis(catalogo):
    assert {t["id"] for t in catalogo["times"]} == {"pagamentos", "risco", "plataforma", "dados"}
    assert "analista-de-produto" in {c["id"] for c in catalogo["cargos"]}
    assert catalogo["niveis"] == ["junior", "pleno", "senior"]


async def test_admissao_valida_com_gestor(diretorio, catalogo):
    extraido = PedidoExtraido(tipo="admissao", pessoa="Beatriz Nunes", time="plataforma", cargo="engenheiro-de-software", nivel="senior")
    pedido, falta = await diretorio.validar(PID, extraido, catalogo)
    assert falta is None
    assert pedido.email == "beatriz.nunes@nimbus.dev"
    assert pedido.gestor.nome == "Sofia Arantes"
    assert pedido.para_api() == {
        "tipo": "admissao", "pessoa": "Beatriz Nunes", "time": "plataforma",
        "cargo": "engenheiro-de-software", "nivel": "senior",
    }


async def test_aceita_nome_do_time_e_cargo_por_extenso_e_acentos(diretorio, catalogo):
    extraido = PedidoExtraido(tipo="admissao", pessoa="Tiago Prado", time_citado="PLATAFORMA", cargo_citado="Engenheiro de Software", nivel_citado="Sênior")
    pedido, falta = await diretorio.validar(PID, extraido, catalogo)
    assert falta is None and (pedido.time, pedido.cargo, pedido.nivel) == ("plataforma", "engenheiro-de-software", "senior")


@pytest.mark.parametrize(
    ("campos", "campo_faltante", "motivo"),
    [
        ({"tipo": None}, "tipo", "ausente"),
        ({"pessoa": None}, "pessoa", "ausente"),
        ({"pessoa": "Rodrigo"}, "pessoa", "incompleto"),
        ({"time": None, "time_citado": None}, "time", "ausente"),
        ({"time": None, "time_citado": "Jurídico"}, "time", "inexistente"),
        ({"cargo": None}, "cargo", "ausente"),
        ({"cargo": "astronauta", "cargo_citado": "Astronauta"}, "cargo", "inexistente"),
        ({"nivel": None}, "nivel", "ausente"),
        ({"nivel": "master", "nivel_citado": "master"}, "nivel", "inexistente"),
    ],
)
async def test_pergunta_ao_rh_em_vez_de_chutar(diretorio, catalogo, campos, campo_faltante, motivo):
    base = {"tipo": "admissao", "pessoa": "Rodrigo Salles", "time": "dados", "cargo": "analista-de-produto", "nivel": "pleno"}
    extraido = PedidoExtraido(**{**base, **campos})
    pedido, falta = await diretorio.validar(PID, extraido, catalogo)
    assert pedido is None
    assert (falta.campo, falta.motivo) == (campo_faltante, motivo)
    assert falta.pergunta.endswith("?")


async def test_pergunta_cita_o_valor_inexistente(diretorio, catalogo):
    extraido = PedidoExtraido(tipo="admissao", pessoa="Rodrigo Salles", time_citado="Jurídico", cargo="analista-de-produto", nivel="pleno")
    _, falta = await diretorio.validar(PID, extraido, catalogo)
    assert "Jurídico" in falta.pergunta and "Dados" in falta.pergunta


async def test_desligamento_usa_email_do_diretorio(diretorio, catalogo):
    pedido, falta = await diretorio.validar(PID, PedidoExtraido(tipo="desligamento", pessoa="marcos vieira"), catalogo)
    assert falta is None
    assert (pedido.pessoa, pedido.email) == ("Marcos Vieira", "marcos.vieira@nimbus.dev")
    assert pedido.para_api()["time"] is None


async def test_desligamento_de_desconhecido_pergunta(diretorio, catalogo):
    pedido, falta = await diretorio.validar(PID, PedidoExtraido(tipo="desligamento", pessoa="Fulano de Tal"), catalogo)
    assert pedido is None and (falta.campo, falta.motivo) == ("pessoa", "inexistente")


async def test_consultas_ficam_registradas_no_log_do_diretorio_e_na_trilha(diretorio, repo, catalogo):
    await diretorio.consultar_time(PID, "risco")
    trilha = [t for t in repo.trilha(PID) if t["etapa"] == "diretorio.consulta"]
    assert any(t["detalhe"]["ferramenta"] == "consultar_time" for t in trilha)
    log = (RAIZ / "var" / "diretorio-consultas.log").read_text(encoding="utf-8")
    assert "consultar_time" in log and '"risco"' in log


async def test_diretorio_fora_do_ar_levanta_erro_claro(repo):
    d = Diretorio("http://127.0.0.1:1/mcp", repo, timeout_s=2)
    with pytest.raises(ErroDiretorio):
        await d.catalogo(PID)
    await d.fechar()


def test_codigo_nao_le_diretorio_json_nem_importa_nimbus():
    """Fronteira: o diretório só é acessível por MCP e a solução não importa o mundo externo."""
    for arquivo in Path(RAIZ / "esteira").glob("*.py"):
        texto = arquivo.read_text(encoding="utf-8")
        assert "diretorio.json" not in texto, arquivo
        assert "from nimbus" not in texto and "import nimbus" not in texto, arquivo
