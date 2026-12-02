"""Conexão somente leitura ao SQL Server (servidor e banco definidos no .env).

Regras:
- Só comandos iniciados por SELECT ou WITH passam. Qualquer palavra de escrita,
  comando encadeado ou procedimento é rejeitado antes de chegar ao banco.
- Conexão aberta com ApplicationIntent=ReadOnly.
- Timeout de login 10 s; timeout de consulta 30 s (conexao.timeout).
- Configuração lida de .env; sem .env, usa os mesmos valores de .env.example.
"""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pyodbc
from dotenv import load_dotenv

RAIZ = Path(__file__).resolve().parent.parent
load_dotenv(RAIZ / ".env")

TIMEOUT_LOGIN_S = 10
TIMEOUT_CONSULTA_S = 30
TOP_PADRAO = 100

TOP_MAXIMO = 1000  # teto para qualquer limite pedido pelo usuário ou pelo CLI

# Palavras que nunca aparecem em um SELECT de leitura. Checadas só em tokens de palavra
# fora de strings, comentários e identificadores delimitados ([x] ou "x").
_PALAVRAS_PROIBIDAS = frozenset({
    "INSERT", "UPDATE", "DELETE", "DROP", "ALTER", "CREATE", "EXEC", "EXECUTE",
    "MERGE", "TRUNCATE", "GRANT", "REVOKE", "DENY", "BULK", "INTO",
    "OPENROWSET", "OPENQUERY", "OPENDATASOURCE", "OPENXML",
    "WAITFOR", "DBCC", "SHUTDOWN", "KILL", "BACKUP", "RESTORE", "RECONFIGURE",
    "DECLARE", "SET", "USE", "BEGIN", "COMMIT", "ROLLBACK", "SAVE", "GO",
    "UPDATETEXT", "WRITETEXT", "READTEXT", "CHECKPOINT", "PRINT", "RAISERROR",
    "THROW", "REVERT", "SETUSER", "ENABLE", "DISABLE",
})
# Prefixos de procedimentos/funções de sistema que leem arquivos, logs ou executam código.
_PREFIXOS_PROIBIDOS = ("XP_", "SP_", "FN_XE", "FN_TRACE", "FN_DBLOG", "FN_DUMP_DBLOG", "FN_GET_AUDIT")


class ComandoNaoPermitido(ValueError):
    """Lançado quando o SQL não é um SELECT puro."""


@dataclass
class Resultado:
    colunas: list[str]
    linhas: list[tuple[Any, ...]]
    tempo_s: float
    sql: str
    truncado_em: int | None = None
    aviso: list[str] = field(default_factory=list)


def banco_padrao() -> str:
    from catalogo import bancos
    return bancos.PADRAO


def connection_string(banco: str | None = None) -> str:
    servidor = os.getenv("SQL_SERVER") or "localhost"
    banco = banco or banco_padrao()
    driver = os.getenv("SQL_DRIVER", "ODBC Driver 17 for SQL Server")
    trusted = os.getenv("SQL_TRUSTED_CONNECTION", "yes")
    intent = os.getenv("SQL_APPLICATION_INTENT", "ReadOnly")
    usuario = os.getenv("SQL_USER")
    if usuario:  # login SQL; a senha vem só do .env, nunca do código
        auth = f"UID={usuario};PWD={{{os.getenv('SQL_PASSWORD', '')}}};"
    else:
        auth = f"Trusted_Connection={trusted};"
    extra = os.getenv("SQL_EXTRA", "")  # ex.: TrustServerCertificate=yes;
    return (
        f"DRIVER={{{driver}}};SERVER={servidor};DATABASE={banco};"
        f"{auth}ApplicationIntent={intent};{extra}"
    )


def conectar(banco: str | None = None) -> pyodbc.Connection:
    """Abre conexão somente leitura. Erros de login sobem com contexto."""
    try:
        cn = pyodbc.connect(connection_string(banco), timeout=TIMEOUT_LOGIN_S)
    except pyodbc.Error as exc:
        raise ConnectionError(
            f"Falha ao conectar em {os.getenv('SQL_SERVER') or 'localhost'}/"
            f"{banco or banco_padrao()} "
            f"({'usuário SQL' if os.getenv('SQL_USER') else 'autenticação Windows'}): {exc}"
        ) from exc
    cn.timeout = TIMEOUT_CONSULTA_S
    return cn


@dataclass(frozen=True)
class _Token:
    tipo: str   # "palavra", "ident" ([x] ou "x"), "str", "num", "sym"
    texto: str
    pos: int    # posição inicial no SQL original
    fim: int    # posição final (exclusiva)


_CHARS_PALAVRA = frozenset("_@#$")


def _tokenizar(sql: str) -> list[_Token]:
    """Tokenizador de uma passada no estilo do SQL Server.

    Trata, nesta ordem e sem ambiguidade: comentário de linha (termina em LF ou CR),
    comentário de bloco aninhado, string ('...' e N'...', com '' como escape),
    identificador delimitado ([...] com ]] e "..." com ""), número e palavra.
    Qualquer construção não fechada é rejeitada, para nunca deixar texto "escondido".
    """
    toks: list[_Token] = []
    i, n = 0, len(sql)
    while i < n:
        c = sql[i]
        if c.isspace():
            i += 1
            continue
        if sql.startswith("--", i):
            j = i + 2
            while j < n and sql[j] not in ("\r", "\n"):  # SQL Server encerra '--' em CR ou LF
                j += 1
            i = j
            continue
        if sql.startswith("/*", i):
            prof, j = 1, i + 2
            while j < n and prof:
                if sql.startswith("/*", j):
                    prof, j = prof + 1, j + 2
                elif sql.startswith("*/", j):
                    prof, j = prof - 1, j + 2
                else:
                    j += 1
            if prof:
                raise ComandoNaoPermitido("Comentário /* */ não fechado.")
            i = j
            continue
        if c == "'" or (c in "Nn" and i + 1 < n and sql[i + 1] == "'"):
            j = i + (2 if c != "'" else 1)
            while True:
                k = sql.find("'", j)
                if k == -1:
                    raise ComandoNaoPermitido("String não fechada.")
                if k + 1 < n and sql[k + 1] == "'":
                    j = k + 2
                    continue
                break
            toks.append(_Token("str", sql[i:k + 1], i, k + 1))
            i = k + 1
            continue
        if c in "[\"":
            fecha = "]" if c == "[" else '"'
            j = i + 1
            while True:
                k = sql.find(fecha, j)
                if k == -1:
                    raise ComandoNaoPermitido(f"Identificador '{c}' não fechado.")
                if k + 1 < n and sql[k + 1] == fecha:
                    j = k + 2
                    continue
                break
            toks.append(_Token("ident", sql[i + 1:k].replace(fecha * 2, fecha), i, k + 1))
            i = k + 1
            continue
        if c.isdigit():
            m = re.compile(r"\d+(?:\.\d*)?(?:[eE][+-]?\d+)?").match(sql, i)
            toks.append(_Token("num", m.group(0), i, m.end()))
            i = m.end()  # letras coladas viram outra palavra: '1DROP' -> 1, DROP
            continue
        if c.isalpha() or c in _CHARS_PALAVRA:
            j = i + 1
            while j < n and (sql[j].isalnum() or sql[j] in _CHARS_PALAVRA):
                j += 1
            toks.append(_Token("palavra", sql[i:j], i, j))
            i = j
            continue
        toks.append(_Token("sym", c, i, i + 1))
        i += 1
    return toks


def _nome(t: _Token) -> str | None:
    return t.texto if t.tipo in ("palavra", "ident") else None


def _checar_nomes_multipartes(toks: list[_Token], banco: str | None = None) -> None:
    """Bloqueia leitura fora do banco atual: banco.esquema.objeto e servidor.banco.esquema.objeto."""
    banco_atual = (banco or banco_padrao()).upper()
    i = 0
    while i < len(toks):
        if _nome(toks[i]) is None:
            i += 1
            continue
        partes, j = [toks[i].texto], i + 1
        while j < len(toks) and toks[j].tipo == "sym" and toks[j].texto == ".":
            if j + 1 < len(toks) and _nome(toks[j + 1]) is not None:
                partes.append(toks[j + 1].texto)
                j += 2
            else:  # 'master..tabela': parte vazia
                partes.append("")
                j += 1
        if len(partes) >= 4:
            raise ComandoNaoPermitido(f"Nome com servidor vinculado não é permitido: '{'.'.join(partes)}'.")
        if len(partes) == 3 and partes[0].upper() != banco_atual:
            raise ComandoNaoPermitido(
                f"Consulta a outro banco não é permitida ('{partes[0]}'); o escopo é o banco {banco_atual.title()}."
            )
        i = j if j > i + 1 else i + 1


def validar_somente_leitura(sql: str, banco: str | None = None) -> str:
    """Devolve o SQL (sem ';' final) se for SELECT puro; senão lança ComandoNaoPermitido."""
    if not isinstance(sql, str) or not sql.strip():
        raise ComandoNaoPermitido("SQL vazio.")
    toks = _tokenizar(sql)
    while toks and toks[-1].tipo == "sym" and toks[-1].texto == ";":
        toks.pop()
    if not toks:
        raise ComandoNaoPermitido("SQL vazio.")
    if any(t.tipo == "sym" and t.texto == ";" for t in toks):
        raise ComandoNaoPermitido("Comandos encadeados (';') não são permitidos.")
    primeira = toks[0].texto.upper() if toks[0].tipo == "palavra" else toks[0].texto
    if primeira not in ("SELECT", "WITH"):
        raise ComandoNaoPermitido(f"Apenas SELECT/WITH são permitidos; recebido '{primeira}'.")
    for t in toks:
        if t.tipo == "palavra" and t.texto.upper() in _PALAVRAS_PROIBIDAS:
            raise ComandoNaoPermitido(
                f"Palavra não permitida em consulta somente leitura: '{t.texto.upper()}'."
            )
        nome = _nome(t)
        if nome and nome.upper().startswith(_PREFIXOS_PROIBIDOS):
            raise ComandoNaoPermitido(f"Procedimento/função de sistema não permitido: '{nome}'.")
    _checar_nomes_multipartes(toks, banco)
    return sql[: toks[-1].fim].strip()


def _aplicar_top(sql: str, top: int | None) -> tuple[str, int | None]:
    """Limita cada SELECT de nível superior a TOP n (n <= TOP_MAXIMO).

    - SELECT sem TOP recebe TOP n (depois de DISTINCT/ALL, se houver).
    - TOP maior que n é reduzido para n.
    - Vale para todos os SELECT de nível 0: partes de UNION e o SELECT principal de CTE.
    - Consultas com OFFSET/FETCH ficam como estão (TOP é inválido com OFFSET); o limite
      é garantido por fetchmany em executar_select.
    Devolve (sql, n) se algo foi alterado, ou (sql, None) se nada mudou.
    """
    if top is None:
        return sql, None
    toks = _tokenizar(sql)
    if any(t.tipo == "palavra" and t.texto.upper() == "OFFSET" for t in toks):
        return sql, None
    edicoes: list[tuple[int, int, str]] = []  # (inicio, fim, texto) no SQL original
    prof = 0
    for idx, t in enumerate(toks):
        if t.tipo == "sym" and t.texto == "(":
            prof += 1
        elif t.tipo == "sym" and t.texto == ")":
            prof -= 1
        elif prof == 0 and t.tipo == "palavra" and t.texto.upper() == "SELECT":
            k = idx + 1
            if k < len(toks) and toks[k].tipo == "palavra" and toks[k].texto.upper() in ("DISTINCT", "ALL"):
                k += 1
            if k < len(toks) and toks[k].tipo == "palavra" and toks[k].texto.upper() == "TOP":
                num = toks[k + 1] if k + 1 < len(toks) else None
                if num is not None and num.tipo == "num" and float(num.texto) > top:
                    edicoes.append((num.pos, num.fim, str(top)))
                elif num is not None and num.tipo == "sym" and num.texto == "(":
                    # TOP (expressão): fetchmany garante o limite
                    pass
            else:
                ancora = toks[k - 1].fim
                edicoes.append((ancora, ancora, f" TOP {top}"))
    if not edicoes:
        return sql, None
    for ini, fim, texto in sorted(edicoes, reverse=True):
        sql = sql[:ini] + texto + sql[fim:]
    return sql, top


def executar_select(
    sql: str,
    top: int | None = TOP_PADRAO,
    conexao: pyodbc.Connection | None = None,
    banco: str | None = None,
) -> Resultado:
    """Executa um SELECT somente leitura com limite de linhas e timeout de consulta.

    top=None desliga o limite: uso exclusivo dos scripts internos de catálogo
    (extrair.py), nunca de SQL vindo do usuário. Para o resto, top é limitado a
    TOP_MAXIMO e aplicado duas vezes: TOP no SQL (servidor) e fetchmany (cliente).
    """
    if top is not None:
        top = max(1, min(int(top), TOP_MAXIMO))
    sql_ok = validar_somente_leitura(sql, banco)
    sql_final, truncado = _aplicar_top(sql_ok, top)
    avisos: list[str] = []

    fechar = conexao is None
    cn = conexao or conectar(banco)
    try:
        cn.timeout = TIMEOUT_CONSULTA_S
    except AttributeError:
        pass  # conexões simuladas nos testes
    inicio = time.perf_counter()
    cur = None
    try:
        cur = cn.cursor()
        cur.execute(sql_final)
        colunas = [d[0] for d in cur.description] if cur.description else []
        if not cur.description:
            linhas = []
        elif top is None:
            linhas = [tuple(r) for r in cur.fetchall()]
        else:
            linhas = [tuple(r) for r in cur.fetchmany(top + 1)]
            if len(linhas) > top:
                linhas = linhas[:top]
                avisos.append(f"Resultado cortado em {top} linhas (limite de exploração).")
    except pyodbc.Error as exc:
        estado = exc.args[0] if exc.args else ""
        tipo = "timeout" if estado in ("HYT00", "HYT01") else "erro do servidor"
        raise RuntimeError(
            f"Falha ao executar consulta ({tipo}; limite {TIMEOUT_CONSULTA_S}s): {exc}\nSQL: {sql_final}"
        ) from exc
    finally:
        if cur is not None:
            try:
                cur.close()
            except (pyodbc.Error, AttributeError):
                pass
        if fechar:
            cn.close()
    return Resultado(
        colunas=colunas,
        linhas=linhas,
        tempo_s=round(time.perf_counter() - inicio, 3),
        sql=sql_final,
        truncado_em=truncado,
        aviso=avisos,
    )


if __name__ == "__main__":  # smoke manual
    r = executar_select("SELECT @@VERSION AS versao")
    print(r.linhas[0][0].splitlines()[0], f"({r.tempo_s}s)")
