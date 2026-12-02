"""Catálogo fictício de vendas usado nos testes (nenhum banco real envolvido).

Monta um schema.json no formato do extrator, aponta os módulos para uma pasta temporária
e roda sensiveis -> conceitos -> juncoes, como o fluxo real faz depois da varredura.
"""

from __future__ import annotations

import json


def _col(nome, tipo, chave=False, nulavel=True):
    base = tipo.split("(")[0]
    return {"nome": nome, "tipo": tipo, "tipo_base": base, "nulavel": nulavel, "chave": chave,
            "descricao": None, "origem_descricao": None, "rotulo": nome, "tipo_rm": None}


def _tab(nome, linhas, colunas, fks=()):
    return {"esquema": "dbo", "nome": nome, "tipo": "tabela", "pode_select": True, "acesso_negado_motivo": None,
            "linhas_aprox": linhas, "tamanho_mb": 1.0, "fks": list(fks), "hash": nome.lower(), "prefixo": None,
            "modulo": None, "colunas": colunas}


def _fk(nome, ref, cols):
    return {"nome": nome, "ref_tabela": ref, "colunas": cols, "ref_colunas": cols}


SCHEMA = {
    "dbo.CLIENTE": _tab("CLIENTE", 500, [
        _col("CODCLIENTE", "varchar(10)", chave=True, nulavel=False),
        _col("RAZAOSOCIAL", "varchar(120)"),
        _col("CIDADE", "varchar(60)"),
        _col("UF", "char(2)"),
    ]),
    "dbo.PEDIDO": _tab("PEDIDO", 12000, [
        _col("NUMPEDIDO", "varchar(12)", chave=True, nulavel=False),
        _col("CODCLIENTE", "varchar(10)"),
        _col("DATAEMISSAO", "datetime"),
        _col("STATUS", "varchar(20)"),
        _col("VALORTOTAL", "decimal(18,2)"),
    ], fks=[_fk("FK_PEDIDO_CLIENTE", "dbo.CLIENTE", ["CODCLIENTE"])]),
    "dbo.ITEMPEDIDO": _tab("ITEMPEDIDO", 40000, [
        _col("NUMPEDIDO", "varchar(12)", nulavel=False),
        _col("CODPRODUTO", "varchar(15)", nulavel=False),
        _col("QUANTIDADE", "decimal(18,4)"),
        _col("VALORUNITARIO", "decimal(18,2)"),
    ], fks=[_fk("FK_ITEM_PEDIDO", "dbo.PEDIDO", ["NUMPEDIDO"]), _fk("FK_ITEM_PRODUTO", "dbo.PRODUTO", ["CODPRODUTO"])]),
    "dbo.PRODUTO": _tab("PRODUTO", 800, [
        _col("CODPRODUTO", "varchar(15)", chave=True, nulavel=False),
        _col("DESCRICAO_PRODUTO", "varchar(200)"),
    ]),
    "dbo.FUNCIONARIO": _tab("FUNCIONARIO", 50, [
        _col("MATRICULA", "int", chave=True, nulavel=False),
        _col("NOME_FUNCIONARIO", "varchar(120)"),
        _col("CPF", "char(11)"),
        _col("EMAIL", "varchar(120)"),
        _col("DTNASCIMENTO", "date"),
    ]),
    "dbo.PEDIDO_2019": _tab("PEDIDO_2019", 9000, [
        _col("NUMPEDIDO", "varchar(12)", chave=True, nulavel=False),
        _col("CODCLIENTE", "varchar(10)"),
        _col("STATUS", "varchar(20)"),
    ]),
}


def montar(pasta, monkeypatch):
    """Grava o catálogo fictício em `pasta` e aponta os módulos do banco padrão para ela."""
    from catalogo import bancos, conceitos, extrair, juncoes, montador, sensiveis, validar

    pasta.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(extrair, "DIR_CATALOGO", pasta)
    monkeypatch.setattr(extrair, "ARQ_SCHEMA", pasta / "schema.json")
    monkeypatch.setattr(extrair, "ARQ_META", pasta / "_meta.json")
    monkeypatch.setattr(extrair, "DIR_LOG", pasta / "log")
    monkeypatch.setattr(conceitos, "ARQ_CONCEITOS", pasta / "conceitos.json")
    monkeypatch.setattr(montador, "ARQ_CONCEITOS", pasta / "conceitos.json")
    monkeypatch.setattr(juncoes, "ARQ_JUNCOES", pasta / "juncoes.json")
    monkeypatch.setattr(sensiveis, "ARQ_SENSIVEIS", pasta / "sensiveis.json")
    monkeypatch.setattr(validar, "ARQ_SENSIVEIS", pasta / "sensiveis.json")
    monkeypatch.setitem(bancos.BANCOS[bancos.PADRAO], "dir", pasta)
    montador._CACHE.clear()

    (pasta / "schema.json").write_text(json.dumps(SCHEMA, ensure_ascii=False), encoding="utf-8")
    meta = extrair.gerar_meta(SCHEMA, "completo", {"adicionadas": list(SCHEMA), "alteradas": [], "removidas": []})
    (pasta / "_meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    sensiveis.executar()
    conceitos.executar()
    juncoes.executar(validar=0)
    return pasta
