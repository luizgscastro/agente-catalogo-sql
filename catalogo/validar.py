"""Validador de consulta gerada (Tarefa 3.3).

Executa um SELECT somente leitura (limite de 100 linhas) e confere que os valores
esperados aparecem **juntos na mesma linha** do resultado. Isso evita aprovar uma junção
errada que espalha os valores por linhas diferentes.

Regras de aprovação:
- pelo menos um valor esperado (sem valor esperado, nada foi conferido: não aprova);
- pelo menos uma linha contendo todos os valores esperados;
- a consulta precisa passar pelo filtro somente leitura e executar sem erro.

Dados pessoais (LGPD): na amostra impressa, valores de texto são mascarados
quando a coluna está em sensiveis.json OU quando o nome da coluna não é uma coluna
conhecida do catálogo (alias, expressão, coluna sem nome). As colunas dos valores
esperados não são mascaradas, porque o próprio usuário as informou.

Uso:
    python -m catalogo.validar "SELECT ..." --espera PEDIDO=PED-001234 --espera CLIENTE=CLI-0042
    python -m catalogo.validar --arquivo consulta.sql --espera PEDIDO=PED-001234
    ... --json   # saída em JSON
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from dataclasses import asdict, dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path

from catalogo import bancos, db, extrair

ARQ_SENSIVEIS = extrair.DIR_CATALOGO / "sensiveis.json"
RAIZ = extrair.RAIZ
TOP_VALIDACAO = 100

_RE_NUMERO = re.compile(r"^-?(0|[1-9]\d*)([.,]\d+)?$")


@dataclass
class Validacao:
    ok: bool
    sql: str
    linhas: int
    tempo_s: float | None
    colunas: list[str]
    esperados: list[dict]
    amostra: list[list]
    avisos: list[str] = field(default_factory=list)
    erro: str | None = None
    linha_com_todos: int | None = None  # índice da primeira linha que contém todos os esperados


def _arq_sensiveis(banco: str | None = None):
    return ARQ_SENSIVEIS if bancos.nome_valido(banco) == bancos.PADRAO else bancos.caminhos(banco).sensiveis


def _colunas_sensiveis(banco: str | None = None) -> set[str]:
    """Nomes de coluna sensíveis. Sem sensiveis.json a máscara não tem base: falha explícita."""
    arq = _arq_sensiveis(banco)
    if not arq.exists():
        raise FileNotFoundError(
            f"{arq} não existe; rode `python -m catalogo.sensiveis` antes de validar (LGPD)."
        )
    dados = json.loads(arq.read_text(encoding="utf-8"))
    nomes: set[str] = set()
    for t in dados.get("tabelas", {}).values():
        nomes.update(c.upper() for c in t.get("colunas", {}))
        if t.get("tabela_de_pessoa"):
            nomes.add("NOME")
    return nomes


def _colunas_conhecidas(banco: str | None = None) -> set[str]:
    schema = extrair.carregar_schema_salvo(banco)
    return {c["nome"].upper() for t in schema.values() for c in t["colunas"]}


def _mascarar(valor, coluna: str, sensiveis: set[str]):
    if valor is None or coluna.upper() not in sensiveis:
        return valor
    s = str(valor)
    if re.fullmatch(r"[\d.\-/ ]+", s):
        return "***"
    iniciais = "".join(p[0] for p in s.split() if p)[:4]
    return f"{iniciais}***"


def _normalizar(v) -> str:
    """Normaliza para comparar valor esperado com valor do banco.

    Número só é tratado como número quando tem forma decimal estrita, sem zero à esquerda
    ('6.00' = '6' = 6, '1,32' = '1.32'). Códigos como '00123' continuam texto, e inteiros
    longos são comparados com precisão exata (Decimal). Texto: sem espaços nas pontas e
    sem diferenciar maiúsculas.
    """
    if v is None:
        return ""
    if isinstance(v, (int, float, Decimal)) and not isinstance(v, bool):
        try:
            return format(Decimal(str(v)).normalize(), "f")
        except InvalidOperation:
            return str(v)
    s = str(v).strip()
    if _RE_NUMERO.match(s):
        d = Decimal(s.replace(",", "."))
        return format(d.normalize(), "f") if d != 0 else "0"
    # sem acento e sem maiúsculas: 'Preparação' = 'Preparacao' (as tabelas usam collations diferentes)
    return "".join(ch for ch in unicodedata.normalize("NFKD", s) if not unicodedata.combining(ch)).casefold()


def parse_esperados(itens: list[str]) -> list[dict]:
    out = []
    for it in itens:
        if "=" not in it:
            raise ValueError(f"--espera deve ser COLUNA=valor, recebido: {it}")
        col, val = it.split("=", 1)
        if not col.strip() or not val.strip():
            raise ValueError(f"--espera com coluna ou valor vazio: '{it}'")
        out.append({"coluna": col.strip(), "valor": val.strip()})
    return out


def _mascarar_literais(msg: str) -> str:
    """Mensagens do driver podem citar valores do banco entre aspas; mascara antes de mostrar."""
    corpo, sep, sql = msg.partition("\nSQL:")
    # só o trecho em que o servidor cita um valor de dado ("... value 'X' ...")
    return re.sub(r"(value|valor) '[^']*'", r"\1 '***'", corpo, flags=re.IGNORECASE) + sep + sql


def validar(sql: str, esperados: list[dict], top: int = TOP_VALIDACAO, previa: int = 10,
            banco: str | None = None) -> Validacao:
    banco = bancos.nome_valido(banco)
    sensiveis = _colunas_sensiveis(banco)
    try:
        r = db.executar_select(sql, top=top, banco=banco)
    except db.ComandoNaoPermitido as exc:
        return Validacao(ok=False, sql=sql, linhas=0, tempo_s=None, colunas=[], esperados=esperados,
                         amostra=[], erro=f"Consulta bloqueada pelo filtro somente leitura: {exc}")
    except (RuntimeError, ConnectionError) as exc:
        return Validacao(ok=False, sql=sql, linhas=0, tempo_s=None, colunas=[], esperados=esperados,
                         amostra=[], erro=_mascarar_literais(str(exc)))

    avisos = list(r.aviso)
    col_idx: dict[str, int] = {}
    for i, c in enumerate(r.colunas):
        if c.upper() in col_idx:
            avisos.append(f"coluna '{c}' aparece mais de uma vez no resultado; usada a primeira")
        else:
            col_idx[c.upper()] = i

    resultado_esperados: list[dict] = []
    indices: list[tuple[int, str]] = []
    for e in esperados:
        idx = col_idx.get(e["coluna"].upper())
        if idx is None:
            resultado_esperados.append({**e, "encontrado": False,
                                        "motivo": f"coluna '{e['coluna']}' não está no resultado ({', '.join(r.colunas)})"})
            continue
        alvo = _normalizar(e["valor"])
        indices.append((idx, alvo))
        achou = any(_normalizar(l[idx]) == alvo for l in r.linhas)
        resultado_esperados.append({**e, "encontrado": achou,
                                    "motivo": None if achou else f"valor não apareceu nas {len(r.linhas)} linhas retornadas (limite {top})"})

    linha_com_todos = None
    if indices and len(indices) == len(esperados):
        for n, l in enumerate(r.linhas):
            if all(_normalizar(l[i]) == alvo for i, alvo in indices):
                linha_com_todos = n
                break

    ok = bool(esperados) and linha_com_todos is not None
    if not esperados:
        avisos.append("nenhum valor esperado informado: nada foi conferido, validação não aprovada")
    elif all(e["encontrado"] for e in resultado_esperados) and linha_com_todos is None:
        avisos.append("todos os valores aparecem, mas em linhas diferentes: provável junção ou agregação errada")
    if len(r.linhas) == 0:
        avisos.append("consulta retornou 0 linhas")

    # máscara da prévia: só dados pessoais. Alias/expressão só é mascarado quando o SQL
    # referencia alguma coluna sensível (ex.: NOME AS colaborador).
    conhecidas = _colunas_conhecidas(banco)
    colunas_esperadas = {e["coluna"].upper() for e in esperados}
    palavras_sql = {t.texto.upper() for t in db._tokenizar(sql) if t.tipo in ("palavra", "ident")}
    usa_sensivel = bool(palavras_sql & sensiveis)
    mascarar = {c.upper() for c in r.colunas
                if c.upper() not in colunas_esperadas
                and (c.upper() in sensiveis or (usa_sensivel and c.upper() not in conhecidas))}
    if usa_sensivel:
        mascarar.add("")  # coluna sem nome (expressão) que pode carregar dado pessoal
    amostra = []
    for l in r.linhas[:previa]:
        linha = []
        for v, c in zip(l, r.colunas):
            if isinstance(v, str) and c.upper() in mascarar:
                linha.append(_mascarar(v, c, mascarar))
            else:
                linha.append(v)
        amostra.append(linha)
    if any(c.upper() in sensiveis for c in r.colunas):
        avisos.append("há colunas sensíveis no resultado; amostra mascarada (LGPD). Prefira o ID interno a nomes.")
    if any(c.upper() in mascarar and c.upper() not in sensiveis for c in r.colunas):
        avisos.append("colunas derivadas de dado pessoal saem mascaradas na prévia (os dados reais não mudam).")

    return Validacao(ok=ok, sql=r.sql, linhas=len(r.linhas), tempo_s=r.tempo_s, colunas=r.colunas,
                     esperados=resultado_esperados, amostra=amostra, avisos=avisos, linha_com_todos=linha_com_todos)


def tabela_markdown(colunas: list[str], linhas: list[list], largura: int = 40) -> str:
    """Prévia em tabela Markdown, pronta para colar ou ler no terminal."""
    def cel(x):
        if x is None:
            return "NULL"
        s = " ".join(str(x).replace("|", "/").splitlines())
        if s.endswith(" 00:00:00"):
            s = s[:-9]
        return s if len(s) <= largura else s[: largura - 1] + "…"
    out = ["| " + " | ".join(colunas) + " |", "|" + "---|" * len(colunas)]
    out += ["| " + " | ".join(cel(x) for x in l) + " |" for l in linhas]
    return chr(10).join(out)


def imprimir(v: Validacao) -> None:
    print("VALIDAÇÃO:", "OK" if v.ok else "FALHOU")
    if v.erro:
        print("erro:", v.erro)
        return
    print(f"linhas: {v.linhas} | tempo: {v.tempo_s}s | colunas: {', '.join(v.colunas)}")
    for e in v.esperados:
        print(f"  [{'ok' if e['encontrado'] else 'X '}] {e['coluna']} = {e['valor']}" + (f"  ({e['motivo']})" if e["motivo"] else ""))
    if v.linha_com_todos is not None:
        print(f"  todos os valores esperados na linha {v.linha_com_todos + 1}")
    for a in v.avisos:
        print("  aviso:", a)
    if v.amostra:
        print()
        print(f"PRÉVIA ({len(v.amostra)} de {v.linhas} linhas lidas):")
        print(tabela_markdown(v.colunas, v.amostra))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Valida um SELECT contra valores esperados.")
    p.add_argument("sql", nargs="?", help="texto do SELECT")
    p.add_argument("--arquivo", type=Path, help="arquivo .sql com a consulta")
    p.add_argument("--espera", action="append", default=[], help="COLUNA=valor (repetível; obrigatório ao menos um)")
    p.add_argument("--top", type=int, default=TOP_VALIDACAO, help=f"limite de linhas (máximo {db.TOP_MAXIMO})")
    p.add_argument("--previa", type=int, default=10, help="linhas mostradas na prévia (padrão 10)")
    p.add_argument("--json", action="store_true", help="saída em JSON")
    p.add_argument("--banco", default=None, help="nome do banco (padrão: o banco padrão)")
    a = p.parse_args(argv)
    if a.arquivo:
        sql = a.arquivo.read_text(encoding="utf-8")
    elif a.sql:
        sql = a.sql
    else:
        p.error("informe o SQL ou --arquivo")
    try:
        esperados = parse_esperados(a.espera)
    except ValueError as exc:
        p.error(str(exc))
    v = validar(sql, esperados, top=a.top, previa=a.previa, banco=a.banco)
    if a.json:
        print(json.dumps(asdict(v), ensure_ascii=False, default=str, indent=1))
    else:
        imprimir(v)
    return 0 if v.ok else 1


if __name__ == "__main__":
    sys.exit(main())
