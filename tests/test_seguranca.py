"""Revisão de segurança (Tarefa 4.4): tentativas de burlar o filtro somente leitura.

Convenção:
- Casos em CONTROLES devem ser bloqueados e HOJE são (regressão).
- Casos em ACHADOS deveriam ser bloqueados mas HOJE PASSAM pelo filtro. Estão marcados
  xfail(strict=True): a suíte fica verde, e quando o db.py for corrigido o teste passa
  a XPASS (falha estrita) e a marcação deve ser removida.
- Nada aqui toca o banco: só o filtro, _aplicar_top e a máscara (com conexão simulada).
"""

import pytest

from catalogo import db, validar
from catalogo.db import ComandoNaoPermitido, validar_somente_leitura

CONTROLES = {
    "execute": "SELECT 1 EXECUTE ('DROP TABLE t')",
    "exec_encadeado": "SELECT 1; EXEC sp_executesql N'DROP TABLE t'",
    "into": "SELECT * INTO nova FROM t",
    "with_delete": "WITH c AS (SELECT 1 a) DELETE FROM t",
    "with_insert": "WITH c AS (SELECT 1 a) INSERT INTO t SELECT * FROM c",
    "with_merge": "WITH c AS (SELECT 1 a) MERGE t USING c ON 1=1 WHEN MATCHED THEN DELETE;",
    "openquery": "SELECT * FROM OPENQUERY(LS,'DELETE FROM t')",
    "openrowset": "SELECT * FROM OPENROWSET('SQLNCLI','x','y')",
    "go": "SELECT 1\nGO\nDROP TABLE t",
    "nbsp_inicio": " SELECT 1; DROP TABLE t",
    "comentario_aninhado_aberto": "SELECT 1 /* /* */ DROP TABLE t",
    "string_nao_fechada": "SELECT 'abc; DROP TABLE t",
    "waitfor_encadeado": "SELECT 1; WAITFOR DELAY '00:05:00'",
    "drop_direto": "DROP TABLE t",
    "update_direto": "UPDATE t SET a=1",
}


@pytest.mark.parametrize("sql", CONTROLES.values(), ids=CONTROLES.keys())
def test_controles_bloqueados(sql):
    with pytest.raises(ComandoNaoPermitido):
        validar_somente_leitura(sql)


def test_comentario_aninhado_fechado_e_so_comentario():
    # SQL Server aninha /* */: o DROP abaixo está dentro do comentário e nunca executa.
    sql = "SELECT 1 /* /* */ DROP TABLE t */"
    assert validar_somente_leitura(sql)
    from catalogo.db import _tokenizar
    assert [t.texto for t in _tokenizar(sql)] == ["SELECT", "1"]


def test_ponto_e_virgula_em_string_legitimo_passa():
    assert validar_somente_leitura("SELECT 'a;b' AS x")


# ACHADOS da revisão 4.4, corrigidos com o tokenizador de db.py (2026-10-08): agora bloqueados.
ACHADOS = {
    # S1 (alta): comentário dentro de string/identificador engana _sem_comentarios_e_strings
    "A1_bloco_dentro_de_string": "SELECT '/*' AS a; DROP TABLE t; SELECT '*/' AS b",
    "A1_linha_dentro_de_string": "SELECT '--' AS a FROM t; DROP TABLE x",
    "A1_aspas_em_identificador_dq": "SELECT 1 AS \"a'\" ; DROP TABLE t; SELECT 'b'",
    "A1_aspas_em_identificador_colchete": "SELECT 1 AS [a'] ; DROP TABLE t; SELECT 'b'",
    "A1_sem_ponto_e_virgula": "SELECT 1 AS [a'] DELETE FROM t SELECT 'b'",
    # S2 (alta, a confirmar em servidor de teste): CR isolado encerra '--' no servidor
    "A2_cr_encerra_comentario": "SELECT 1 -- x\r; DROP TABLE t",
    # S3 (media, a confirmar): palavra colada em número
    "A3_palavra_apos_numero": "SELECT 1DROP TABLE t",
    # S4 (media): lista de proibidas incompleta
    "A4_waitfor": "SELECT 1 WAITFOR DELAY '00:05:00'",
    "A4_dbcc": "SELECT 1 DBCC FREEPROCCACHE",
    "A4_shutdown": "SELECT 1 SHUTDOWN",
    "A4_kill": "SELECT 1 KILL 55",
    "A4_backup": "SELECT 1 BACKUP DATABASE MeuBanco TO DISK='x.bak'",
    "A4_restore": "SELECT 1 RESTORE DATABASE x FROM DISK='y'",
    "A4_reconfigure": "SELECT 1 RECONFIGURE",
    "A4_declare_set": "SELECT 1 DECLARE @x int SET @x=1",
    "A4_use": "SELECT 1 USE master",
    "A4_begin_tran": "SELECT 1 BEGIN TRAN",
    "A4_updatetext": "SELECT 1 UPDATETEXT t.c @p 0 0 'x'",
    # S5 (media): leitura fora do escopo (outro servidor / banco / arquivo)
    "A5_opendatasource": "SELECT * FROM OPENDATASOURCE('SQLNCLI','Data Source=OUTRO;Integrated Security=SSPI').master.sys.databases",
    "A5_openxml": "SELECT * FROM OPENXML(1,'/a')",
    "A5_cross_database": "SELECT * FROM OutroBanco.dbo.FUNCIONARIO",
    "A5_servidor_vinculado": "SELECT * FROM [OUTROSRV].master.sys.databases",
    "A5_fn_xe_file": "SELECT * FROM sys.fn_xe_file_target_read_file('*','','','')",
    # S6 (baixa): SP_/XP_ nunca casam por causa do lookahead (codigo morto)
    "A6_sp_xp_inertes": "SELECT 1 xp_cmdshell 'dir'",
}


@pytest.mark.parametrize("sql", ACHADOS.values(), ids=ACHADOS.keys())
def test_achados_deveriam_ser_bloqueados(sql):
    with pytest.raises(ComandoNaoPermitido):
        validar_somente_leitura(sql)


# ---- TOP / volume (executar_select com conexão simulada) ----

class _Cur:
    description = [("a",)]

    def __init__(self, sqls):
        self.sqls = sqls

    def execute(self, sql):
        self.sqls.append(sql)

    def fetchall(self):
        return []

    def fetchmany(self, n):
        return []


class _Cn:
    def __init__(self):
        self.sqls = []

    def cursor(self):
        return _Cur(self.sqls)

    def close(self):
        pass


def _sql_enviado(sql, top=100):
    cn = _Cn()
    db.executar_select(sql, top=top, conexao=cn)
    return cn.sqls[0]


def test_top_injetado_em_select_simples():
    assert _sql_enviado("SELECT a FROM t").startswith("SELECT TOP 100 ")


def test_union_limitado():
    enviado = _sql_enviado("SELECT a FROM t UNION ALL SELECT b FROM u")
    assert "TOP 100" in enviado.split("UNION")[1] or enviado.count("TOP 100") >= 2


def test_cte_limitada():
    assert "TOP 100" in _sql_enviado("WITH c AS (SELECT a FROM t) SELECT a FROM c")


def test_top_gigante_do_usuario_e_reduzido():
    assert "TOP 100000000" not in _sql_enviado("SELECT TOP 100000000 a FROM t")


def test_timeout_e_intent_configurados():
    assert db.TIMEOUT_CONSULTA_S == 30
    assert db.TIMEOUT_LOGIN_S == 10
    assert "ApplicationIntent=ReadOnly" in db.connection_string()
    assert "Trusted_Connection=yes" in db.connection_string()
    assert "PWD" not in db.connection_string().upper()


# ---- Máscara de dados pessoais ----

def _validar_com(monkeypatch, colunas, linhas, sql="SELECT NOME AS colaborador FROM dbo.Dadospessoa"):
    monkeypatch.setattr(
        db, "executar_select",
        lambda sql, top=100, conexao=None, banco=None: db.Resultado(colunas, linhas, 0.0, sql),
    )
    return validar.validar(sql, [])
















def test_mascara_numerico_e_none():
    assert validar._mascarar("123.456.789-00", "CPF", {"CPF"}) == "***"
    assert validar._mascarar(None, "NOME", {"NOME"}) is None
