"""Fluxo completo sobre o catálogo fictício de vendas: sem banco, sem dados reais."""

import json

import pytest

from catalogo import bancos, db, dominio, exemplos, montador
from tests import catalogo_exemplo


@pytest.fixture()
def cat(tmp_path, monkeypatch):
    catalogo_exemplo.montar(tmp_path / "catalogo", monkeypatch)
    return montador.carregar_catalogo()


def _col(plano, cab):
    return next(c for c in plano.colunas if c["cabecalho"] == cab)


def test_sem_config_usa_um_banco_do_env():
    assert bancos.PADRAO in bancos.BANCOS
    assert bancos.nome_valido(None) == bancos.PADRAO
    with pytest.raises(ValueError):
        bancos.nome_valido("banco-que-nao-existe")


def test_conceitos_do_dominio_viram_colunas_reais(cat, tmp_path):
    dados = json.loads((tmp_path / "catalogo" / "conceitos.json").read_text(encoding="utf-8"))["conceitos"]
    colunas_pedido = {c["coluna"] for c in dados["pedido"]["colunas"]}
    assert "dbo.PEDIDO.NUMPEDIDO" in colunas_pedido
    assert "dbo.ITEMPEDIDO.NUMPEDIDO" in colunas_pedido


def test_termo_de_negocio_encontra_coluna_fisica(cat):
    cands = montador.resolver_cabecalho(cat, "PEDIDO")
    assert cands and cands[0].coluna == "NUMPEDIDO"


def test_copia_historica_perde_para_tabela_atual(cat):
    cands = montador.resolver_cabecalho(cat, "PEDIDO")
    assert not cands[0].tabela.endswith("_2019")


def test_tabela_unica_quando_cobre_tudo(cat):
    p = montador.planejar("", ["PEDIDO", "CLIENTE", "STATUS"], sondar=False)
    assert all(c["status"] == "ok" for c in p.colunas)
    assert len(p.tabelas) == 1 and "JOIN" not in p.sql_previa


def test_juncao_entre_pedido_e_produto(cat):
    p = montador.planejar("", ["PEDIDO", "DESCRICAO_PRODUTO"], sondar=False)
    assert _col(p, "DESCRICAO_PRODUTO")["status"] == "ok"
    assert len(p.tabelas) >= 2 and "JOIN" in p.sql_previa
    db.validar_somente_leitura(p.sql_final)


def test_termo_inexistente_fica_nao_encontrado(cat):
    p = montador.planejar("", ["PEDIDO", "XPTO_INEXISTENTE"], sondar=False)
    assert _col(p, "XPTO_INEXISTENTE")["status"] == "nao_encontrado"


def test_exemplo_vira_filtro(cat):
    p = montador.planejar("", ["PEDIDO", "STATUS"], {"PEDIDO": "PED-001234"}, sondar=False)
    assert "PED-001234" in p.sql_previa


def test_dados_pessoais_marcados(cat, tmp_path):
    s = json.loads((tmp_path / "catalogo" / "sensiveis.json").read_text(encoding="utf-8"))["tabelas"]
    func = s["dbo.FUNCIONARIO"]["colunas"]
    assert {"CPF", "EMAIL", "DTNASCIMENTO"} <= set(func)


def test_formato_de_valor_do_dominio():
    assert exemplos.formato("PED-001234")[1] == ["pedido"]
    assert exemplos.formato("texto qualquer") is None


def test_sugestoes_vem_do_dominio():
    assert montador.sugestoes() == [t[0] for t in dominio.TERMOS.values() if t]
