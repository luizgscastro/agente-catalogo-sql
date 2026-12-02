"""Evidência da Tarefa 1.1: 1 positivo (SELECT 1) e negativos de escrita/encadeamento."""

import pytest

from catalogo import db


def test_select_1_passa_no_filtro():
    assert db.validar_somente_leitura("SELECT 1").startswith("SELECT")




@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO dbo.PEDIDO (TABELA) VALUES ('x')",
        "DELETE FROM dbo.PEDIDO",
        "DROP TABLE dbo.PEDIDO",
        "SELECT 1; DROP TABLE dbo.PEDIDO",
        "UPDATE dbo.PEDIDO SET TABELA = 'x'",
        "EXEC sp_who",
        "SELECT * INTO dbo.copia FROM dbo.PEDIDO",
        "  -- comentario\n TRUNCATE TABLE dbo.PEDIDO",
        "",
    ],
)
def test_comandos_de_escrita_sao_rejeitados(sql):
    with pytest.raises(db.ComandoNaoPermitido):
        db.validar_somente_leitura(sql)


def test_palavra_proibida_dentro_de_string_nao_bloqueia():
    # 'DELETE' dentro de literal é dado, não comando.
    assert db.validar_somente_leitura("SELECT 1 WHERE 'DELETE' = 'DELETE'")


def test_top_nao_duplica_quando_ja_existe():
    sql, trunc = db._aplicar_top("SELECT TOP 5 * FROM dbo.PEDIDO", 100)
    assert sql.count("TOP") == 1 and trunc is None


def test_connection_string_e_readonly():
    cs = db.connection_string()
    assert "ApplicationIntent=ReadOnly" in cs
    assert "Trusted_Connection=yes" in cs


def test_login_sql_quando_usuario_configurado(monkeypatch):
    monkeypatch.setenv("SQL_USER", "leitor")
    monkeypatch.setenv("SQL_PASSWORD", "x;y")
    cs = db.connection_string("MeuBanco")
    assert "UID=leitor;" in cs and "PWD={x;y};" in cs and "Trusted_Connection" not in cs


def test_autenticacao_windows_por_padrao(monkeypatch):
    monkeypatch.delenv("SQL_USER", raising=False)
    assert "Trusted_Connection=yes;" in db.connection_string("MeuBanco")
