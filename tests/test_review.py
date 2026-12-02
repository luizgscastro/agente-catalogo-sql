"""Testes que demonstram achados da revisão de código (regressões que não podem voltar).

Cada teste ENCODA o comportamento correto; enquanto o achado estiver aberto o teste
FALHA. Nenhum usa o banco (db.executar_select / conectar são substituídos).
"""

import copy
import json
from unittest.mock import MagicMock

import pytest

from catalogo import conceitos, db, extrair, juncoes, validar


def _resultado(colunas, linhas):
    return db.Resultado(colunas=colunas, linhas=linhas, tempo_s=0.0, sql="SELECT 1")


# --- B1: db.py - '--' dentro de string esconde comando encadeado -------------
def test_B1_hifens_em_string_nao_escondem_comando_encadeado():
    with pytest.raises(db.ComandoNaoPermitido):
        db.validar_somente_leitura("SELECT '--' ; DROP TABLE dbo.PEDIDO")


def test_B1_barra_asterisco_em_string_nao_escondem_comando():
    with pytest.raises(db.ComandoNaoPermitido):
        db.validar_somente_leitura("SELECT '/*' ; DELETE FROM dbo.PEDIDO ; SELECT '*/'")


# --- I1: db.py - XP_/SP_ nunca casam; lista negra incompleta -----------------
@pytest.mark.parametrize("sql", ["SELECT 1 xp_cmdshell 'dir'", "SELECT * FROM sp_executesql",
                                 "SELECT * FROM [xp_dirtree]"])
def test_I1_prefixos_xp_sp_casam_procedimentos(sql):
    # _RE_PROIBIDA foi substituída pelo tokenizador (db._tokenizar); o teste mira o comportamento.
    with pytest.raises(db.ComandoNaoPermitido):
        db.validar_somente_leitura(sql)


@pytest.mark.parametrize("sql", ["SELECT 1 KILL 55", "SELECT 1 SHUTDOWN",
                                 "SELECT * FROM OPENDATASOURCE('SQLNCLI','x').d.dbo.t"])
def test_I1_comandos_fora_da_lista_negra(sql):
    with pytest.raises(db.ComandoNaoPermitido):
        db.validar_somente_leitura(sql)


# --- I2: db.py - TOP só no primeiro SELECT de UNION --------------------------
def test_I2_top_cobre_todos_os_ramos_do_union():
    sql, _ = db._aplicar_top("SELECT a FROM t UNION ALL SELECT b FROM u", 100)
    assert sql.upper().count("TOP 100") == 2 or "UNION" not in sql.upper()


# --- I3: validar - valores esperados em linhas diferentes passam -------------


# --- I4: validar - lista de esperados vazia aprova sem checar nada -----------


# --- I5: _normalizar - zeros à esquerda e inteiros grandes -------------------
def test_I5_normalizar_nao_iguala_codigos_diferentes():
    assert validar._normalizar("00123") != validar._normalizar("123")
    assert validar._normalizar("12345678901234567890") != validar._normalizar("12345678901234567891")


# --- I6: sensiveis.json ausente desliga a máscara em silêncio ----------------
def test_I6_sensiveis_ausente_nao_e_silencioso(monkeypatch, tmp_path):
    monkeypatch.setattr(validar, "ARQ_SENSIVEIS", tmp_path / "nao_existe.json")
    with pytest.raises(FileNotFoundError):
        validar._colunas_sensiveis()



# --- I8: validar_pares com lista vazia apaga validações anteriores -----------
def test_I8_validar_pares_sem_candidatos_deve_falhar(monkeypatch):
    monkeypatch.setattr(db, "conectar", lambda: MagicMock())
    with pytest.raises(ValueError):
        juncoes.validar_pares([], 5)


def test_I10_varredura_vazia_nao_sobrescreve_catalogo(monkeypatch, tmp_path):
    arq = tmp_path / "schema.json"
    arq.write_text(json.dumps({"dbo.T": {"hash": "x", "colunas": []}}), encoding="utf-8")
    monkeypatch.setattr(extrair, "DIR_CATALOGO", tmp_path)
    monkeypatch.setattr(extrair, "ARQ_SCHEMA", arq)
    monkeypatch.setattr(extrair, "ARQ_META", tmp_path / "_meta.json")
    monkeypatch.setattr(extrair, "DIR_LOG", tmp_path / "log")
    monkeypatch.setattr(extrair, "RAIZ", tmp_path)
    monkeypatch.setattr(extrair, "ler_schema_do_banco", lambda *a, **k: {})
    try:
        extrair.executar(incremental=False)
    except Exception:
        pass
    assert json.loads(arq.read_text(encoding="utf-8")) != {}


# --- I11: hash ignora 'chave' e descrição do dicionário; incremental não as atualiza --
def test_I11_incremental_atualiza_chave_e_descricao():
    col = {"nome": "OS", "tipo": "varchar(20)", "tipo_base": "varchar", "nulavel": False,
           "chave": False, "descricao": None}
    t = {"hash": "", "linhas_aprox": 1, "pode_select": True, "acesso_negado_motivo": None, "colunas": [col]}
    t["hash"] = extrair._hash_colunas(t["colunas"])
    antigo = {"dbo.T": t}
    novo = copy.deepcopy(antigo)
    novo["dbo.T"]["colunas"][0].update(chave=True, descricao="Ordem de serviço")
    diff = extrair.comparar(antigo, novo)
    mesclado = extrair.mesclar_incremental(copy.deepcopy(antigo), novo, diff)
    assert mesclado["dbo.T"]["colunas"][0]["chave"] is True
    assert mesclado["dbo.T"]["colunas"][0]["descricao"] == "Ordem de serviço"
